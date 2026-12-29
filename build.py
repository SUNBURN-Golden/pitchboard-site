#!/usr/bin/env python3
"""Static site generator for The Pitchboard. No dependencies (Python 3.9+).
Usage: python3 build.py [--out dist] [--today YYYY-MM-DD] [--demo-sponsor]
Reads data/outlets.json + data/calls.json (+ optional data/sponsors.json), writes static HTML to dist/.
"""
import argparse
import datetime as dt
import html
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

from editorial_data import (CURRENT_PAY, call_phase, iso_date, kst_today, matching_rate,
                            nbcc_date, pay_status as classify_pay, public_records, slug, unpaid)
from sitecheck import check_site
from staging import promote

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, default=Path('dist'))
parser.add_argument('--today', type=iso_date, default=kst_today())
parser.add_argument('--demo-sponsor', action='store_true')
args = parser.parse_args()
DEST = ROOT / args.out
TODAY = args.today
DEMO = args.demo_sponsor
SITE="The Pitchboard"
CONTACT="pitchboard@soulbound.co.kr"
CONTACT_LINK=f'<a href="mailto:{CONTACT}">{CONTACT}</a>'
ARCHIVE="https://pitchboard.beehiiv.com"
BASE="https://pitchboard.soulbound.co.kr"
PAGES=[]
FORM_SCRIPT='<script async src="https://subscribe-forms.beehiiv.com/v3/loader.js" data-beehiiv-form="6644fe0d-dba8-4266-a8c5-25a8155c3783"></script>'
ATTR_SCRIPT='<script type="text/javascript" async src="https://subscribe-forms.beehiiv.com/attribution.js"></script>'
def subscribe_box(h='Get the weekly Open Calls email',note=True,keep_loader=False):
    n='<p class="sm muted">Free and weekly. Unsubscribe any time. beehiiv handles email signups; see <a class="tap-target" href="/about/#privacy">how we handle your email</a>.</p>' if note else ''
    loader=f'<details class="bhv-embed-details"><summary class="sm muted">Direct beehiiv form</summary><div class="bhv-embed-wrap">{FORM_SCRIPT}</div></details>' if keep_loader else ''
    return f'''<section class="subscribe" aria-label="Subscribe"><h2>{h}</h2>
<form class="pb-sub-form" action="https://pitchboard.beehiiv.com/create" method="post" data-beehiiv-form-id="6644fe0d-dba8-4266-a8c5-25a8155c3783">
<input type="hidden" name="sent_from_orchid" value="true">
<input type="hidden" name="double_opt" value="false">
<input type="hidden" name="auto_login_enabled" value="true">
<label class="sr-only" for="pb-sub-email">Email address</label>
<input id="pb-sub-email" class="pb-sub-input" type="email" name="email" placeholder="Enter your email" aria-label="Email address" autocomplete="email" required>
<button class="btn pb-sub-btn" type="submit">Get weekly Open Calls</button>
<p class="pb-sub-msg sm" role="status" aria-live="polite" hidden></p>
</form>{loader}{n}</section>'''
STALE_DAYS=90
PAID_CHECK_DAYS=30
esc=lambda s: html.escape(str(s),quote=True) if s is not None else ''
def load_json(name):
    return json.loads((ROOT / 'data' / name).read_text(encoding='utf-8'))

try:
    public_outlets, cd = public_records(load_json('outlets.json'), load_json('calls.json'), TODAY)
    outlets = [dict(row, slug=slug(row['name'])) for row in public_outlets]
    phases = {c['id']: call_phase(c, TODAY) for c in cd['calls']}
except ValueError as error:
    parser.error(str(error))
active_calls = [c for c in cd['calls'] if phases[c['id']] != 'closed']
closed_calls = [c for c in cd['calls'] if phases[c['id']] == 'closed']
sponsors = load_json('sponsors.json') if (ROOT/'data/sponsors.json').exists() else {"featured":[],"digest_slot":None}
if DEMO:
    sponsors={"featured":[{"outlet":"The Yale Review","label":"DEMO - not a real sponsorship"}],"digest_slot":{"sponsor":"Example MFA Program (demo)","text":"This is a demo of how a paid sponsor slot is labeled. Not a real advertiser.","link":"#"}}
featured={f['outlet'] for f in sponsors['featured']}
STATUS={'open':('Open','s-open','Accepting pitches or submissions at the time we checked.'),
 'pitch-first':('Pitch first','s-pitch','You must pitch before writing; finished drafts are not wanted or are secondary.'),
 'closed':('Closed','s-closed','Not accepting pitches/submissions for criticism when checked.'),
 'periodic-calls':('Calls only','s-calls','Takes work only during announced calls or windows.'),
 'no-public-guidelines':('No public guidelines','s-none','We found no public freelance pitch page; status is unknown.')}
def d_(s):
    date = iso_date(s)
    if date is None:
        raise ValueError('expected a non-null date')
    return date
def fmt(s): 
    x=d_(s); return f"{x.day} {x.strftime('%b %Y')}"
def age(r): return (TODAY-d_(r['last_checked'])).days
def badge(r):
    l,c,t=STATUS.get(r['status'],('Unknown','s-none',''))
    return f'<span class="badge {c}" title="{esc(t)}">{l}</span>'
def checked(r):
    a=age(r); stale=a>STALE_DAYS
    s=f'<span class="checked{" stale" if stale else ""}">Last checked {date_time(r["last_checked"])}'
    s+=f' <span class="ago" data-checked-age="{r["last_checked"]}">({max(a, 0)} day{"s" if a!=1 else ""} ago)</span>'
    if stale: s+=' <span class="badge s-stale">Stale: re-check</span>'
    return s+'</span>'
def short(s,n=70):
    if not s: return '<span class="muted">not recorded</span>'
    return esc(s if n is None or len(s)<=n else s[:n].rsplit(' ',1)[0]+'…')
def pay_status(r):
    return classify_pay(r, TODAY)

def current_pay_usd(r):
    return r.get('pay_usd_max') if pay_status(r) in CURRENT_PAY else None

def pay_src_label(r,compact=False):
    status=pay_status(r)
    if status=='no_pay': return 'Does not pay'
    if status=='unknown': return 'Amount not stated' if r.get('pays') or not compact else ''
    date=nbcc_date(r)
    if status=='historical':
        if compact: return f'Old rate sheet (NBCC {date.year})' if date else 'Old rate sheet'
        return f'Historical NBCC rate sheet from {fmt(date.isoformat())}, older than two years' if date else 'Historical NBCC rate sheet, date unknown'
    if compact: return ''
    if status=='reported':
        when=f' from {fmt(date.isoformat())}' if date else ''
        return f'NBCC rate-sheet figure{when}, possibly out of date'
    return "Current figure from the outlet's own page"

def top_figure(r,amount):
    label=f'${amount:,}'
    pieces=[rate['piece'] for rate in r.get('pay_rates',[]) if rate['usd']==amount]
    return label+(' · '+esc(' / '.join(pieces)) if pieces else '')

def piece_rates(r):
    labels=[]
    for rate in r.get('pay_rates',[]):
        piece=rate['piece']
        amount=f"${rate['usd']:,.2f}" if rate['usd']%1 else f"${rate['usd']:,}"
        if rate.get('currency') and rate['currency']!='USD':
            amount=f"{rate['currency']} {rate['amount']:,} (~US{amount})"
        labels.append(f'{piece[0].upper()+piece[1:]}: {amount}')
    return f'<div class="sm muted">{esc(" · ".join(labels))}</div>' if labels else ''

def call_pay_usd(call,outlet):
    if 'pay_usd' in call: return call['pay_usd']
    if unpaid(call.get('pay')): return 0
    if pay_status(outlet) not in CURRENT_PAY: return None
    if outlet.get('pay_rates'):
        return matching_rate(outlet['pay_rates'], call.get('pay_piece'))
    return current_pay_usd(outlet)

VER={'outlet_page_fetched':'Outlet page read directly','outlet_page_search_excerpt':"Outlet page text seen via a search excerpt (site may block non-browser reads)",'third_party_only':'Only third-party sources found; treat as unconfirmed','nbcc_only':'NBCC sheet only; not checked on the outlet page'}
PRIMARY_NAV=[('/outlets/','Directory'),('/calls/','Calls'),('/alerts/','Alerts')]
MORE_NAV=[('/newsletter/','Newsletter'),('/advertise/','Advertise'),('/methodology/','Methodology'),('/about/','About'),('/signup/','Sign up')]
def page(path,title,body,desc="Where to pitch book reviews and cultural criticism: pay, word counts, pitch rules, and open/closed status with last-checked dates.",extra_head='',active=None,layout=None):
    cur=' aria-current="page"'
    main_cls='wrap '+layout if layout else 'wrap'
    current=active or path
    nav=''.join('<a href="%s"%s>%s</a>'%(h,cur if current==h else '',l) for h,l in PRIMARY_NAV)
    more=''.join('<a href="%s"%s>%s</a>'%(h,cur if current==h else '',l) for h,l in MORE_NAV)
    t=f'{title} · {SITE}' if title!=SITE else f'{SITE}: paid book review & criticism outlets, with last-checked dates'
    if path=='/404':
        canon=BASE+path
        extra_head='<meta name="robots" content="noindex">'+extra_head
    else:
        canon=BASE+path.rstrip('/')+'/'
        PAGES.append(canon)
    title_html, desc_html, canon_html=esc(t), esc(desc), esc(canon)
    image_html=esc(BASE+'/static/og-image.png')
    out=f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title_html}</title><meta name="description" content="{desc_html}">
<link rel="canonical" href="{canon_html}">
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
<link rel="icon" type="image/png" sizes="32x32" href="/static/favicon-32.png">
<link rel="icon" type="image/png" sizes="16x16" href="/static/favicon-16.png">
<link rel="apple-touch-icon" sizes="180x180" href="/static/apple-touch-icon.png">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(SITE)}">
<meta property="og:title" content="{title_html}">
<meta property="og:description" content="{desc_html}">
<meta property="og:url" content="{canon_html}">
<meta property="og:image" content="{image_html}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="The Pitchboard — Where to pitch, and what it pays.">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title_html}">
<meta name="twitter:description" content="{desc_html}">
<meta name="twitter:image" content="{image_html}">
<link rel="stylesheet" href="/static/style.css">{extra_head}</head><body>
<a class="skip" href="#main">Skip to content</a>
<header class="top"><div class="wrap bar"><a class="brand" href="/">The Pitchboard</a>
<nav aria-label="Main">{nav}<details class="nav-more"><summary>More</summary><div>{more}</div></details></nav></div></header>
<main id="main" class="{main_cls}">{body}</main>
<footer class="wrap foot"><p>Data last built {fmt(TODAY.isoformat())}. Facts come from each outlet's public pages and are dated; always confirm on the outlet's own page before pitching. <a href="/methodology/">How we check</a> · <a href="/advertise/">Sponsored items are always labeled</a></p>
<p class="sm">Corrections or sponsorship: {CONTACT_LINK} · <a href="{ARCHIVE}" rel="noopener">Newsletter archive</a> · <a href="/newsletter/">Subscribe</a></p></footer>
<script src="/static/app.js" defer></script>{ATTR_SCRIPT}</body></html>'''
    p=OUT/path.strip('/')/'index.html' if path!='/404' else OUT/'404.html'
    p.parent.mkdir(parents=True,exist_ok=True); p.write_text(out,encoding='utf-8')
def sponsor_slot():
    s=sponsors.get('digest_slot')
    if s: return f'<aside class="sponsor"><span class="label">Sponsored</span><p><strong>{esc(s["sponsor"])}</strong>: {esc(s["text"])}</p></aside>'
    return '<aside class="sponsor open-slot"><span class="label">Sponsored</span><p>This sponsor slot is available (writing programs, presses, tools). It always carries this label and never changes any outlet\'s data or order. <a href="/advertise/">Details</a></p></aside>'
def directory_pay(r):
    labels=[]
    if r.get('pay_rates') and r.get('pay_usd_max') is not None:
        labels.append(top_figure(r,r['pay_usd_max']))
    status=pay_src_label(r,compact=True)
    if status: labels.append(status)
    return short(r.get('pays'))+''.join(f'<div class="muted sm">{label}</div>' for label in labels)

def paid_terms(r):
    terms = r['pays']
    if 'nbcc' in terms.lower():
        terms = '; '.join(part for part in terms.split('; ')
                          if part.strip() and 'nbcc' not in part.lower())
    elif re.search(r'\bhistorical\b', terms, re.I):
        terms = ''
    if terms:
        return esc(terms)
    url = r.get('source_url') or r['pitch_guidelines_url']
    return f'<a href="{esc(url)}" rel="noopener">Check pay at the outlet</a>'

def row(r, *, detailed=False):
    status=pay_status(r)
    maximum=current_pay_usd(r)
    has_pay=status in CURRENT_PAY and (maximum is not None or r.get('pay_usd_per_word') is not None)
    f=r['name'] in featured
    star=' <span class="label sm">Featured · Sponsored</span>' if f else ''
    search = sort_pay = ''
    guidelines = ''
    word_count = r.get('word_count')
    if detailed:
        guidelines = (f'<div class="sm"><a href="{esc(r["pitch_guidelines_url"])}" rel="noopener" '
                      f'aria-label="Pitch guidelines for {esc(r["name"])}">Pitch guidelines</a></div>')
        pay = paid_terms(r)
        if r.get('word_count_source') == 'nbcc' or 'NBCC' in (word_count or '').upper():
            word_count = None
    else:
        hay=' '.join(str(r.get(k) or '') for k in ('name','pays','word_count','notes','region','status')).lower()
        search = f' data-text="{esc(hay)}"'
        sort_pay = f' data-paymax="{maximum if maximum is not None else ""}"'
        pay = directory_pay(r)
    length = short(word_count, None if detailed else 40)
    return (f'<tr role="row" data-status="{esc(r["status"])}" data-region="{esc(r["region"])}" data-pay="{int(has_pay)}" data-paystatus="{status}"{sort_pay} data-checked="{esc(r["last_checked"])}" data-featured="{"1" if f else "0"}"{search}>'
     f'<td role="cell" data-label="Outlet" class="n"><a href="/outlets/{r["slug"]}/">{esc(r["name"])}</a>{star}<div class="muted sm">{esc(r["region"])}</div>{guidelines}</td>'
     f'<td role="cell" data-label="Status">{badge(r)}</td><td role="cell" data-label="Pay (as published)">{pay}</td><td role="cell" data-label="Word count">{length}</td><td role="cell" data-label="Last checked" class="chk">{checked(r)}</td></tr>')
HEAD='<thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">Outlet</th><th role="columnheader" scope="col">Status</th><th role="columnheader" scope="col">Pay (as published)</th><th role="columnheader" scope="col">Word count</th><th role="columnheader" scope="col">Last checked</th></tr></thead>'
def table(rs,id_='', *, detailed=False):
    rs=sorted(rs,key=lambda r:(r['name'] not in featured,r['name'].lower()))
    idattr=(' id="%s"'%id_) if id_ else ''
    return f'<div class="tablewrap"><table role="table" class="outlets"{idattr}>{HEAD}<tbody role="rowgroup">{"".join(row(r, detailed=detailed) for r in rs)}</tbody></table></div>'
cnt=lambda s:sum(1 for r in outlets if r['status']==s)
def call_deadline(c):
    return iso_date(c.get('deadline'))

def call_status(c):
    ddl=call_deadline(c)
    opens=iso_date(c.get('opens'))
    if phases[c['id']] == 'closed': return 'Closed', 's-closed'
    if opens and opens>TODAY:
        k=(opens-TODAY).days
        return f'Opens in {k} day{"s" if k!=1 else ""}', 's-calls'
    if not ddl: return 'Rolling', 's-open'
    n=(ddl-TODAY).days
    return ('Closes today' if n==0 else f'{n} day{"s" if n!=1 else ""} left'), 's-open'

def date_time(date, attr=''):
    return f'<time datetime="{date}"{attr}>{fmt(date)}</time>'

def call_badge(c):
    label, style=call_status(c)
    return f'<span class="badge {style}" data-call-status data-opens="{esc(c.get("opens"))}">{label}</span>'

def call_dates(c):
    dates=[]
    if iso_date(c.get('opens')): dates.append('Opens '+date_time(c['opens']))
    dates.append('Deadline '+date_time(c['deadline'], ' data-deadline') if call_deadline(c) else 'No deadline stated')
    return ' · '.join(dates)

calls_by_outlet={}
for c in active_calls:
    calls_by_outlet.setdefault(c['outlet'], []).append(c)

def outlet_calls(name):
    calls=calls_by_outlet.get(name, [])
    if not calls: return ''
    items=''.join(f'''<li data-call><a href="/calls/#{esc(c['id'])}">{esc(c['title'])}</a> {call_badge(c)}
<div class="sm">{call_dates(c)}</div></li>''' for c in calls)
    return f'<h2>Calls &amp; deadlines</h2><ul>{items}</ul>'

# The call kind is the source type. The established choices survive a quiet season.
CALL_KINDS=sorted({c['type'] for c in cd['calls']} | {
    'Reading window', 'Competition', 'Rolling call', 'Themed issue', 'Fellowship', 'Rolling applications',
})
ALERT_GENRES={
    'books': ('Books & reviews', r'books?|literar\w+|literature|novels?|review essays?|presses'),
    'arts': ('Arts & visual culture', r'arts?|artists?|visual culture|exhibitions?|galler(?:y|ies)|museums?|photography'),
    'film-tv': ('Film & TV', r'films?|cinema|television|tv|documentar(?:y|ies)'),
    'music': ('Music', r'music|albums?|gigs?|recordings?'),
    'poetry': ('Poetry', r'poetry|poems?|poets?|verse'),
    'culture': ('General culture', r'cultur\w+|criticism|commentary|creative nonfiction'),
}
ALERT_REGIONS={
    'worldwide': ('Open to writers anywhere', r'global|worldwide|international'),
    'US': ('United States', r'u\.?s\.?a?|united states'),
    'UK': ('United Kingdom', r'u\.?k|united kingdom'),
    'Canada': ('Canada', r'canada'),
    'Australia': ('Australia', r'australia'),
    'Ireland': ('Ireland', r'ireland'),
    'South Africa': ('South Africa', r'south africa'),
    'other': ('Other regions', None),
}

def alert_feed():
    catalog={r['name']:r for r in outlets}
    calls=[]
    for call in active_calls:
        outlet=catalog.get(call['outlet'], {})
        keywords=' '.join((call['outlet'], outlet.get('notes') or '', call['title'], call.get('details') or ''))
        genres=[key for key, (_, pattern) in ALERT_GENRES.items() if re.search(rf'\b(?:{pattern})\b', keywords, re.I)]
        region=outlet.get('region') or call['outlet']
        regions=[key for key, (_, pattern) in ALERT_REGIONS.items() if pattern and re.search(rf'\b(?:{pattern})\b', region, re.I)]
        pay=call.get('pay')
        opens=iso_date(call.get('opens'))
        deadline=call_deadline(call)
        calls.append({
            'id':call['id'], 'title':call['title'], 'outlet_id':outlet.get('id'), 'outlet':call['outlet'],
            'url':call['link'], 'outlet_url':f"/outlets/{outlet['slug']}/" if outlet else f"/calls/#{call['id']}",
            'kind':call['type'], 'genres':genres or ['culture'], 'regions':regions or ['other'],
            'worldwide':'worldwide' in regions, 'pay_usd':call_pay_usd(call,outlet), 'pay_status':pay_status(outlet), 'pay':pay or outlet.get('pays'),
            'opens':opens.isoformat() if opens else None, 'deadline':deadline.isoformat() if deadline else None,
        })
    return {
        'calls':calls, 'genres':list(ALERT_GENRES), 'kinds':CALL_KINDS, 'regions':list(ALERT_REGIONS),
        'outlets': {
            r['id']: {
                'pay_usd_max': current_pay_usd(r),
                'pay_rates': [{'piece': rate['piece'], 'usd': rate['usd']}
                              for rate in r.get('pay_rates', [])] if pay_status(r) in CURRENT_PAY else [],
            } for r in outlets
        },
    }

def choices(options):
    return ''.join(f'<option value="{esc(value)}">{esc(label)}</option>' for value,label in options)

def alert_choices(name, title, options, note='Leave all unchecked for Any.'):
    boxes=''.join(f'<label><input type="checkbox" name="{name}" value="{esc(key)}"> {esc(label)}</label>'
                  for key,label in options)
    return f'<fieldset><legend>{title}</legend><p class="sm muted">{note}</p><div class="form-options">{boxes}</div></fieldset>'

def pay_report_box(outlet):
    currencies=[(c,c) for c in ('USD','GBP','EUR','CAD','AUD','KRW')]+[('other','Other')]
    years=range(TODAY.year,2017,-1)
    return f'''<section class="member-panel" aria-labelledby="pay-report-heading">
<h2 id="pay-report-heading">Critic-reported pay (unverified)</h2>
<div data-pay-summary aria-live="polite"><p class="sm muted">Loading reports…</p></div>
<details><summary>Report what you were paid</summary>
<p class="sm muted">No sign-in needed. We publish figures under the <a href="/methodology/#critic-pay">pay report rules</a>.</p>
<form class="member-form" id="pay-report" data-outlet="{outlet['id']}" method="post">
<div class="form-options">
<label>Amount <input name="amount" type="number" inputmode="decimal" step="any" min="0" required></label>
<label>Currency <select name="currency">{choices(currencies)}</select></label>
<label>Unit <select name="unit"><option value="piece">Per piece</option><option value="word">Per word</option></select></label>
<label>Piece type <select name="piece_type">{choices((t.lower(),t) for t in ('Review','Essay','Interview','Other'))}</select></label>
<label>Year <select name="year">{choices((y,y) for y in years)}</select></label>
</div><div hidden><label>Leave blank <input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>
<p><button type="submit" disabled>Submit pay report</button></p><p class="sm" role="status"></p>
</form></details><noscript><p>Pay reports require JavaScript.</p></noscript></section>'''
# Prepare all artifacts in a new tree. A failed render never touches the previous build.
DEST.parent.mkdir(parents=True, exist_ok=True)
staging = tempfile.TemporaryDirectory(dir=DEST.parent, prefix='.pitchboard-build-')
OUT = Path(staging.name) / 'site'

# ---------- Home ----------
openr=sorted([r for r in outlets if r['status'] in('open','pitch-first') and pay_status(r)!='no_pay'],key=lambda r:(r['name'] not in featured,-d_(r['last_checked']).toordinal(),r['name'].lower()))
paytop=sorted((r for r in outlets if current_pay_usd(r) is not None),key=lambda r:(-current_pay_usd(r),r['name'].lower()))[:4]
due = [c for c in active_calls if phases[c['id']] == 'open']
due=sorted(due,key=lambda c:(c['deadline'],str(c.get('id') or '')))[:4]
def toprate(r):
    v=current_pay_usd(r)
    if pay_status(r) in ('historical','unknown'): return f'<span class="rt-text">{pay_src_label(r,compact=True) or "Not recorded"}</span>'
    return f'<b>{top_figure(r,v)}</b>' if v is not None else f'<span class="rt-text">{short(r.get("pays"),80)}</span>'
def rate_row(r):
    return (f'<a class="rate-tr" href="{esc("/outlets/"+r["slug"]+"/")}">'
     f'<span class="rt-outlet"><b>{esc(r["name"])}</b><span class="muted sm">{short(r.get("word_count"),40)} · checked {fmt(r["last_checked"])}</span></span>'
     f'<span class="rt-rate">{toprate(r)}</span><span class="rt-status">{badge(r)}</span><span class="rt-arrow" aria-hidden="true">→</span></a>')
ratetbl=('<div class="rate-tbl"><div class="rate-tr rate-th"><span>Outlet · length · checked</span><span>Top rate</span><span>Status</span><span></span></div>'
 +''.join(rate_row(r) for r in openr[:8])+'</div>')
paycards='<div class="pay-strip">'+''.join(
 f'<a class="pay-card" href="{esc("/outlets/"+r["slug"]+"/")}"><span class="pay-amt">{top_figure(r,current_pay_usd(r))}</span><b>{esc(r["name"])}</b><span class="muted sm">{esc(pay_src_label(r))} · Checked {fmt(r["last_checked"])}</span></a>'
 for r in paytop)+'</div>'
duecards=''.join(f'''<article class="call due-card" data-call><h3>{esc(c["title"])}</h3>
<p><strong>{esc(c["outlet"])}</strong> · {esc(c["type"])} · {call_badge(c)}</p>
<p class="sm">{call_dates(c)} · Pay: {esc(c["pay"])}</p>
<p class="sm"><a href="{esc(c["link"])}" rel="noopener">Outlet page</a> · <a href="/calls/#{esc(c["id"])}">Details</a> · {checked(c)}</p></article>''' for c in due)
if not duecards: duecards='<p class="muted">No upcoming deadlines on the board right now.</p>'
home=f'''<section class="hero home-hero"><h1>Where to pitch, and what it pays.</h1>
<p class="lead muted">Pay, pitch status and deadlines for {len(outlets)} outlets that publish criticism — each entry shows when it was last checked.</p>
<form class="home-search" action="/outlets/" method="get" role="search"><label class="sr" for="home-q">Search outlets</label><input id="home-q" name="q" type="search" placeholder="Search by name, pay, or region"><button type="submit">Search</button></form>
<nav class="status-chips" aria-label="Browse the directory"><a class="status-chip" href="/outlets/?status=open">Open now</a><a class="status-chip" href="/outlets/?sort=pay">Highest pay</a><a class="status-chip" href="/paid-criticism/">Paid book reviews &amp; criticism</a></nav></section>
<section><h2>Highest pay</h2><p class="muted sm">Top of each outlet's stated pay range, in US dollars at approximate October 2026 exchange rates. <a class="tap-target" href="/outlets/?sort=pay">Sort the whole directory by pay</a>.</p>{paycards}</section>
<section class="home-lay"><aside class="home-side"><div class="sticky">{subscribe_box('<span class="kicker">Every Thursday</span>Open Calls')}</div></aside>
<div class="home-main"><h2 id="open-now">Open or pitch-first now</h2><p class="muted">Most recently checked first. Status is what the source noted on each entry said on the check date. <a href="/methodology/">What the statuses mean</a>.</p>{ratetbl}{sponsor_slot()}<p><a href="/outlets/?status=open">See all {cnt('open')} open outlets</a> · <a href="/outlets/">Full directory ({len(outlets)})</a></p></div></section>
<section><h2>Deadlines soon</h2><div class="due-grid">{duecards}</div><p><a href="/calls/">All calls &amp; deadlines</a></p></section>'''
page('/',SITE,home)
# ---------- Directory ----------
regions=sorted({r['region'] for r in outlets})
opts=lambda vals,al:''.join(f'<option value="{esc(v)}">{esc(l)}</option>' for v,l in vals)
dirbody=f'''<h1>Directory</h1><p class="muted">{len(outlets)} outlets. Type to search names, pay and notes. Every row shows when it was last checked.</p>
<p>Browse <a href="/paid-criticism/">outlets that pay for book reviews and cultural criticism</a> by submission method.</p>
<form id="directory-filters" class="filters" action="/outlets/" method="get"><label>Search <input id="f-q" name="q" type="search" placeholder="e.g. translation, $200, UK"></label>
<label>Status <select id="f-status" name="status"><option value="">Any</option><option value="open">Open</option><option value="pitch-first">Pitch first</option><option value="closed">Closed</option><option value="periodic-calls">Calls only</option><option value="no-public-guidelines">No public guidelines</option></select></label>
<label>Region <select id="f-region" name="region"><option value="">Any</option>{"".join(f'<option>{esc(g)}</option>' for g in regions)}</select></label>
<label>Sort <select id="f-sort" name="sort"><option value="">Default (A-Z)</option><option value="pay">Highest pay</option><option value="checked">Recently checked</option></select></label>
<label class="chk2"><input id="f-pay" name="pay" value="1" type="checkbox"> Current pay figure</label><span id="f-count" class="muted" aria-live="polite"></span></form>
<p class="muted">Pay sorting uses only current figures from outlet pages or recent rate sheets. We convert the top of each per-piece range to US dollars at approximate October 2026 rates. Outlets without a converted amount sort last.</p>
{table(outlets,'dir-table')}<noscript><p>Filtering needs JavaScript; the full table above works without it.</p></noscript>'''
page('/outlets/','Directory',dirbody,desc="Search and filter outlets that pay for book reviews and cultural criticism, by status, pay and word count.")
# ---------- Paid criticism ----------
paid_methods = {
    'open': 'These outlets were accepting work when we checked. Read the guidelines to see whether to send a pitch or a finished draft.',
    'pitch-first': 'Send the editor a pitch before you write the full piece.',
}
paid_outlets = [
    r for r in outlets
    if r['status'] in paid_methods
    and pay_status(r) == 'verified' and r.get('pays_source') == 'outlet'
    and ((r.get('pay_usd_max') or 0) > 0 or (r.get('pay_usd_per_word') or 0) > 0)
    and r['verification'] == 'outlet_page_fetched' and r.get('bundle_verified') is True
    and r.get('pitch_guidelines_url') and 0 <= age(r) <= PAID_CHECK_DAYS
]
paid_title = 'Where to Pitch Book Reviews and Cultural Criticism for Pay'
paid_body = f'<h1>{paid_title}</h1>'
if paid_outlets:
    jumps, sections = [], []
    for status, description in paid_methods.items():
        rows = [r for r in paid_outlets if r['status'] == status]
        if not rows:
            continue
        label = STATUS[status][0]
        jumps.append(f'<a class="status-chip" href="#{status}">{label} ({len(rows)})</a>')
        sections.append(f'''<section aria-labelledby="{status}"><h2 id="{status}">{label}</h2>
<p class="muted">{description}</p>{table(rows, detailed=True)}</section>''')
    paid_body += f'''<p class="muted">We checked each outlet’s rates and pitch guidelines on its own site within the past {PAID_CHECK_DAYS} days. Rates may cover categories that are currently closed. Check the guidelines before pitching.</p>
<p class="muted sm">We read unmarked dollar amounts as CAD for Canadian outlets and AUD for Australian outlets.</p>
<nav class="status-chips" aria-label="On this page">{''.join(jumps)}<a class="status-chip" href="#pb-sub-email">Friday newsletter</a></nav>
{''.join(sections)}'''
else:
    paid_body += f'''<p class="notice">We have no open or pitch-first listings with rates and guidelines verified in the past {PAID_CHECK_DAYS} days.
<a href="/outlets/">Browse the full directory</a> or <a href="/calls/">check upcoming calls and deadlines</a>.</p>'''
paid_body += subscribe_box('<span class="kicker">Every Friday</span>Get new calls and deadlines for critics')
page('/paid-criticism/', paid_title, paid_body, active='/outlets/', layout='paid-criticism',
     desc="Compare published rates, piece types and pitch guidelines for book reviews and cultural criticism. See which outlets ask for a pitch first.")
# ---------- Outlet pages ----------
nav_outlets=sorted(outlets,key=lambda r:(r['name'] not in featured,r['name'].lower()))
next_outlet={r['slug']:nav_outlets[(i+1)%len(nav_outlets)] for i,r in enumerate(nav_outlets)}
for r in outlets:
    f=r['name'] in featured
    links=[]
    if r.get('source_url') and r.get('source_url')!=r.get('pitch_guidelines_url'): links.append(f'<a href="{esc(r["source_url"])}" rel="noopener">Source for this entry</a>')
    pitch_cta=f'<a class="btn pitch-cta" href="{esc(r["pitch_guidelines_url"])}" rel="noopener">Pitch guidelines (outlet)</a>' if r.get('pitch_guidelines_url') else ''
    home_btn=f'<a class="btn alt" href="{esc(r["url"])}" rel="noopener">Outlet homepage</a>' if r.get('url') else ''
    cta_row=f'<p class="cta-row">{pitch_cta}{home_btn}</p>' if (pitch_cta or home_btn) else ''
    nxt=next_outlet[r['slug']]
    body=f'''<p class="crumb"><a href="/outlets/">← Directory</a></p>
<h1>{esc(r["name"])} {badge(r)}</h1>{'<p><span class="label">Featured · Sponsored</span> This listing is a paid placement; the data below is unaffected.</p>' if f else ''}
<p class="checkline">{checked(r)} · {esc(VER.get(r["verification"],r["verification"]))}</p>
{cta_row}
<dl class="facts"><dt>Status</dt><dd>{esc(STATUS.get(r["status"],("","",""))[2])}</dd>
<dt>Pay (as published)</dt><dd>{esc(r.get("pays")) if r.get("pays") else '<span class="muted">not recorded</span>'}<div class="sm muted">{pay_src_label(r)}</div>{piece_rates(r)}</dd>
<dt>Word count</dt><dd>{esc(r.get("word_count")) if r.get("word_count") else '<span class="muted">not recorded</span>'}</dd>
<dt>Region</dt><dd>{esc(r["region"])}</dd>
{f'<dt>Links</dt><dd>{" · ".join(links)}</dd>' if links else ''}</dl>
{pay_report_box(r)}
{outlet_calls(r['name'])}
<h2>Pitch notes</h2><p>{esc(r.get("notes") or "No notes yet.")}</p>
<p class="note">Spot something out of date? <a href="/about/#corrections">Tell us</a>. Always confirm on the outlet's own page before pitching; pages change without notice.</p>
<a class="next-outlet" href="/outlets/{nxt['slug']}/">Next outlet: {esc(nxt['name'])} →</a>'''
    page(f'/outlets/{r["slug"]}/',r['name'],body,desc=f'{r["name"]}: pitch status, pay and word count, last checked {fmt(r["last_checked"])}.',active='/outlets/',layout='article')
# ---------- Calls ----------
dated_calls=sorted((c for c in active_calls if call_deadline(c) is not None),key=lambda c:(c['deadline'],c['id']))
ics_url=BASE+'/calls/?utm_source=ics&utm_medium=referral&utm_campaign=viral_w1'
def ics_text(value):
    return (str(value).replace('\\','\\\\').replace('\r\n','\n').replace('\r','\n')
            .replace('\n',r'\n').replace(';',r'\;').replace(',',r'\,'))
def ics_fold(line):
    """Fold at 75 UTF-8 octets, including each continuation's leading space."""
    parts=[]
    part=''
    size=0
    for char in line:
        char_size=len(char.encode('utf-8'))
        if size+char_size>75:
            parts.append(part)
            part=' '
            size=1
        part+=char
        size+=char_size
    parts.append(part)
    return '\r\n'.join(parts)
ics_lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//The Pitchboard//Open Call Deadlines//EN',
           'CALSCALE:GREGORIAN','X-WR-CALNAME:The Pitchboard — Open Call Deadlines']
for c in dated_calls:
    ddl=call_deadline(c)
    title=c['title'] if c['title'].startswith(c['outlet']) else f"{c['outlet']} · {c['title']}"
    description=(f"Pay: {c['pay']}\nDetails: {c['details']}\nSource: {c['link']}\n"
                 f"Last checked: {c.get('last_checked') or ''}\nAll calls: {ics_url}")
    ics_lines.extend(['BEGIN:VEVENT',f"UID:{ics_text(c['id'])}@pitchboard.soulbound.co.kr",
                      f"DTSTAMP:{d_(c.get('last_checked') or c['deadline']).strftime('%Y%m%dT000000Z')}",
                      f"DTSTART;VALUE=DATE:{ddl.strftime('%Y%m%d')}",
                      f"DTEND;VALUE=DATE:{(ddl+dt.timedelta(days=1)).strftime('%Y%m%d')}",
                      f'SUMMARY:{ics_text(title)}',f'DESCRIPTION:{ics_text(description)}',
                      f'URL:{ics_url}','END:VEVENT'])
ics_lines.append('END:VCALENDAR')
ics_path=OUT/'calls/deadlines.ics'
ics_path.parent.mkdir(parents=True,exist_ok=True)
ics_path.write_bytes(('\r\n'.join(ics_fold(line) for line in ics_lines)+'\r\n').encode('utf-8'))
cl=sorted(active_calls,key=lambda c:call_deadline(c) or dt.date.max)
cbody='<h1>Calls &amp; deadlines</h1><p class="muted">Reading windows and calls for criticism, with deadlines. The list is short: it includes only items we have read on the outlet\'s own page. We add themed calls as we confirm them.</p>'
cbody+=f'''<section class="calls-ics-bar" aria-label="Download upcoming deadlines">
<a class="btn calls-ics-btn" href="/calls/deadlines.ics" aria-describedby="calls-ics-note"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 11h18m-13 4h2m4 0h2m-8 3h2"/></svg><span>Add deadlines to your calendar (.ics)</span></a>
<p class="sm muted" id="calls-ics-note">{len(dated_calls)} stated deadlines · Works with Apple Calendar, Google Calendar, and Outlook</p></section>'''
for c in cl:
    cbody+=f'''<article class="call" id="{esc(c["id"])}" data-call><h3>{esc(c["title"])}</h3><p><strong>{esc(c["outlet"])}</strong> · {esc(c["type"])} · {call_badge(c)}</p>
<p>{call_dates(c)} · Pay: {esc(c["pay"])}</p><p>{esc(c["details"])}</p>
<p class="sm"><a href="{esc(c["link"])}" rel="noopener">Outlet page</a> · {checked(c)}</p></article>'''
if closed_calls:
    cbody += '<h2>Closed calls</h2><ul class="watch">' + ''.join(
        f'<li id="{esc(c["id"])}">{esc(c["title"])} · Closed'
        + (f' {date_time(c["deadline"])}' if c.get('deadline') else '') + '</li>'
        for c in sorted(closed_calls, key=lambda c: c.get('deadline') or '', reverse=True)
    ) + '</ul>'
cbody+='<h2>Recently closed or worth watching</h2><ul class="watch">'+''.join(f'<li><strong>{esc(w["outlet"])}</strong>: <span>{esc(w["note"])}</span> <a href="{esc(w["link"])}" rel="noopener">page</a></li>' for w in cd['watch'])+'</ul>'
page('/calls/','Calls & deadlines',cbody,desc="Calendar of themed calls for pitches in criticism and book reviews, with deadlines and sources.")
# ---------- Newsletter ----------
nbody=f'''<h1>The Open Calls newsletter</h1><p class="lead">A weekly email: what opened, what's closing, and one short critical note on an outlet.</p>
{subscribe_box('Subscribe',True,keep_loader=True)}
<h2>What's in an issue</h2><ul><li><strong>Open Calls:</strong> new, changed and closing-soon outlets, each with its last-checked date.</li><li><strong>One critical note:</strong> 150-250 words on a single outlet (pay vs. work, pitch rules, who gets in).</li><li><strong>One labeled sponsor slot.</strong></li></ul>
<h2>Archive</h2><p>Issues go out weekly. Read past issues in the <a href="{ARCHIVE}" rel="noopener">Pitchboard newsletter archive</a>.</p>
<p class="sm muted">Questions or corrections: {CONTACT_LINK}.</p>'''
page('/newsletter/','Newsletter',nbody,desc="Free weekly Open Calls email: which criticism outlets are taking pitches now, with deadlines.",layout='article')
# ---------- Advertise ----------
abody='''<h1>Advertise</h1><p class="lead">Reach writers who pitch criticism. Everything sold here is labeled, and sponsorship never changes an outlet's status, data or order.</p>
<div class="notice"><strong>Draft pricing; nothing is for sale yet.</strong> Prices step up as the list grows; founding rates apply while the list is small.</div>
<div class="tablewrap"><table><thead><tr><th>Product</th><th>Launch (founding)</th><th>500+ subscribers</th><th>2,000+ subscribers</th></tr></thead><tbody>
<tr><td>Newsletter sponsor slot (≤60 words + link), per issue</td><td>$40</td><td>$100</td><td>$200-$300</td></tr>
<tr><td>4-issue sponsor bundle</td><td>$120</td><td>$300</td><td>$600-$900</td></tr>
<tr><td>Featured outlet listing, 30 days</td><td>$50</td><td>$100</td><td>$150</td></tr>
<tr><td>Featured listing, 90 days</td><td>$120</td><td>$250</td><td>$400</td></tr>
<tr><td>Themed-call boost (pinned on Calls + one digest mention)</td><td>$30</td><td>$60</td><td>$100</td></tr></tbody></table></div>
<p class="sm muted">Anchor: CLMP's published newsletter ad rates to a 13,000+ reader list: $100-$125 classified, $240-$300 sponsored content (<a href="https://www.clmp.org/advertise-with-us/" rel="noopener">clmp.org</a>, checked 18 Oct 2026). We price below that until our list is comparable.</p>
<h2>How sponsored items appear</h2>'''+sponsor_slot()+'''<p>Featured listings carry a <span class="label sm">Featured · Sponsored</span> label in tables and on the outlet page. The outlet's status, pay and notes stay exactly as we found them.</p>
<h2>Who it's for</h2><p>MFA and low-residency programs, writing tools, small presses, literary organizations, and magazines recruiting reviewers.</p>
<h2>Book a slot or ask a question</h2><p>Email '''+CONTACT_LINK+''' with what you want to promote and the dates you have in mind. Nothing is for sale until we confirm by reply.</p>'''+subscribe_box('Or see the newsletter first',False)
page('/advertise/','Advertise',abody,desc="Sponsor The Pitchboard: labeled newsletter slots and featured outlet listings for writers who pitch criticism.",layout='article')
# ---------- Methodology ----------
mbody=f'''<h1>Methodology</h1>
<h2>What we record</h2><p>Name, homepage, pitch-guidelines link, pay <em>as published</em>, word count, status, the date we last checked, and the source page. If we did not see a fact, the field is blank or marked "not recorded". We never record private editor emails; we link to the outlet's own guidelines page.</p>
<h2>Statuses</h2><dl class="facts">{"".join(f'<dt>{badge({"status":k})}</dt><dd>{esc(v[2])}</dd>' for k,v in STATUS.items())}</dl>
<h2>Last-checked dates and staleness</h2><p>Every outlet shows the date we last read its page. Entries older than {STALE_DAYS} days get a <span class="badge s-stale">Stale: re-check</span> badge. We re-check entries on a rotating schedule, oldest first, and show the last-checked date on every row.</p>
<h2>Where the facts come from</h2><ul><li><strong>Outlet page read directly:</strong> we fetched the outlet's own guidelines page.</li><li><strong>Outlet page via search excerpt:</strong> some sites block non-browser access; we saw the outlet's own page text in a search excerpt. Confirm by hand.</li><li><strong>NBCC sheet:</strong> the National Book Critics Circle's public publications spreadsheet is used as a lead list. Pay or word counts taken from it are labeled and carry that sheet row's own last-updated date; many are 2022-vintage.</li><li><strong>Third-party only:</strong> flagged as unconfirmed.</li></ul>
<p>Current pay figures come from outlet pages (verified) or NBCC rate sheets updated within the last two years (reported). Older or undated sheet figures are historical, and we distinguish outlets that do not pay from those whose rates are unknown.</p>
<h2 id="critic-pay">Critic-reported pay</h2><p>Report what you were paid without signing in. We use a salted code made from your IP address to limit repeat submissions and check that reports come from different connections. We store that code and the report details.</p>
<p>Reports can appear once we have at least two eligible reports from different connections for the same outlet and pay unit, covering this year and the previous two calendar years. We hold unusually high or low amounts for review by comparing them with the outlet’s recorded per-piece rate and with similar reports. A report approved by a reviewer can appear on its own, including older reports. Rejected reports stay out of the figures.</p>
<p>We show the number of reports, median, range, and latest year in US dollars, with per-piece and per-word rates shown separately. We use approximate exchange rates. Reports in other currencies are kept for review. The directory’s pay field and sorting use the published rates.</p>
<h2>Independence</h2><p>Sponsored and featured items are always labeled. They never change any outlet's status, data, or ordering, apart from a clearly marked featured position. Outlets cannot pay to change what we report.</p>
<h2>Limits</h2><p>Pages change without notice, some outlets do not publish pay, and we may have missed an update. Verify on the outlet's page before pitching, and <a href="/about/#corrections">send corrections</a> to '''+CONTACT_LINK+'''.</p>
<h2 id="privacy">Privacy</h2><p>Accounts are optional and use Google sign-in only. We store your email address and preferences on Cloudflare, which hosts this site. You can change your newsletter choice on your account page. We send custom alerts through Resend to members who turn them on, and each email has an unsubscribe link.</p>
<p>The site does not run its own analytics or ad trackers. If you subscribe to the newsletter, <a href="https://www.beehiiv.com" rel="noopener">beehiiv</a>, our email provider, collects and stores your address under its own <a href="https://www.beehiiv.com/privacy" rel="noopener">privacy policy</a>. We use it only to send the newsletter; you can unsubscribe from any issue. The signup form and beehiiv's attribution script load from beehiiv's servers. To ask us to delete your address, email '''+CONTACT_LINK+'''.</p>'''
page('/methodology/','Methodology',mbody,desc="How The Pitchboard checks outlets, dates every fact, labels sources, and keeps sponsorship separate from data.",layout='article')
# ---------- About ----------
page('/about/','About',f'''<h1>About</h1><p>The Pitchboard is an independent directory for people who write criticism. It is run by a critic who criticizes everything, including the market that pays for criticism. Notes on outlets will be opinionated. The data will not be.</p>
<p class="notice"><strong>Launched October 2026.</strong> The directory is new and still a work in progress; every entry shows when it was last checked. Spot a mistake? <a href="#corrections">Tell us</a>.</p>
<h2 id="corrections">Corrections</h2><p>Spot something out of date or wrong? Outlet editors can ask us to update or remove an entry. Email {CONTACT_LINK} with the outlet name and a link to the page that shows the correct information.</p>
<h2 id="contact">Contact and sponsorship</h2><p>Corrections, press and sponsorship enquiries: {CONTACT_LINK}. See <a href="/advertise/">Advertise</a> for how sponsored items work.</p>
<h2 id="privacy">Privacy</h2><p><a href="https://www.beehiiv.com" rel="noopener">beehiiv</a> handles newsletter signups; it stores your address and sends the emails. Details are on the <a href="/methodology/#privacy">methodology page</a>. Past issues: <a href="{ARCHIVE}" rel="noopener">newsletter archive</a>.</p>''',desc="About The Pitchboard, an independent directory of outlets that pay for book reviews and cultural criticism; corrections and contact.",layout='article')
# ---------- Sign up / Account ----------
AUTH_HEAD='<meta name="robots" content="noindex">'
AUTH_JS='<script src="/static/auth.js" defer></script>'
page('/signup/','Sign up','''<h1>Sign up or log in</h1><p class="lead">Continue with your Google account.</p>
<div class="authbox"><label class="optin"><input type="checkbox" id="newsletter-opt" checked> <span><strong>Get this week's paid pitch calls every Thursday.</strong> Open calls, deadlines and pay, in one short email. Untick anytime on your account page.</span></label>
<button type="button" id="google-btn" class="btn">Continue with Google</button><p id="auth-msg" class="sm muted" role="status"></p></div>
<p class="sm muted">By continuing you agree that we store your email address to run your account. See <a href="/methodology/#privacy">privacy</a>.</p>'''+AUTH_JS,desc="Sign up for The Pitchboard with Google.",extra_head=AUTH_HEAD,layout='article')
page('/account/','Your account','''<h1>Your account</h1><p id="auth-msg" class="sm muted" role="status">Loading…</p>
<div id="account" hidden><p>Signed in as <strong id="acct-email"></strong></p>
<label class="optin"><input type="checkbox" id="acct-newsletter"> <span>Send me this week's paid pitch calls every Thursday.</span></label>
<p><a href="/alerts/">Manage custom email alerts</a></p>
<p><button type="button" id="signout" class="btn">Sign out</button></p></div>'''+AUTH_JS,desc="Your Pitchboard account.",extra_head=AUTH_HEAD,layout='article')
page('/alerts/','Email alerts',f'''<h1>Custom email alerts</h1>
<p class="lead">Get an email when a matching call opens, and reminders 7 and 2 days before its deadline. We group new matches into one email each time we check.</p>
<p id="alerts-loading" class="sm" role="status">Loading your preferences…</p>
<p id="alerts-signin" hidden><a class="btn" href="/signup/">Sign in to set up alerts</a></p>
<form class="member-form" id="alert-prefs" method="post" hidden>
<label class="optin"><input type="checkbox" name="enabled"> Email me matching calls</label>
{alert_choices('genres','Genres',((k,v[0]) for k,v in ALERT_GENRES.items()),'Genres come from words in the listing. Leave all unchecked for Any.')}
{alert_choices('kinds','Kind of call',((k,k) for k in CALL_KINDS))}
{alert_choices('regions','Where you’re eligible',((k,v[0]) for k,v in ALERT_REGIONS.items()),'Choose “Open to writers anywhere” for worldwide calls only. Selecting a country includes worldwide calls too. Leave all unchecked for Any.')}
<p><label>Minimum pay in USD per piece <input name="min_pay_usd" type="number" min="0" max="20000" step="0.01" inputmode="decimal" required value="0"></label></p>
<label class="optin"><input type="checkbox" name="include_unstated_pay" checked> Include calls without a stated per-piece rate</label>
<p><button type="submit">Save preferences</button></p><p class="sm" role="status"></p>
</form><noscript><p>Managing alerts requires JavaScript. <a href="/signup/">Sign in</a>.</p></noscript>''',
     desc="Choose which calls and deadlines The Pitchboard emails you about.",layout='article')
page('/404','Not found','<h1>Page not found</h1><p><a href="/">Back to home</a> · <a href="/outlets/">Directory</a></p>',
     desc="The page you requested could not be found on The Pitchboard.")
# ---------- static ----------
shutil.copytree(ROOT/'static',OUT/'static')
for icon in ('favicon.svg','apple-touch-icon.png'):
    shutil.copyfile(OUT/'static'/icon,OUT/icon)
(OUT/'robots.txt').write_text(f"User-agent: *\nAllow: /\n\nSitemap: {BASE}/sitemap.xml\n")
(OUT/'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!-- The Pitchboard sitemap -->\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+''.join(f'<url><loc>{u}</loc><lastmod>{TODAY.isoformat()}</lastmod></url>\n' for u in sorted(set(PAGES)) if not u.endswith(('/signup/','/account/')))+'</urlset>\n')
(OUT/'outlets.json').write_text(json.dumps(public_outlets, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
(OUT/'alerts-feed.json').write_text(json.dumps(alert_feed(),ensure_ascii=False)+'\n',encoding='utf-8')
shutil.copy(ROOT/'worker/_worker.js',OUT/'_worker.js')
errors = list(check_site(OUT))
if errors:
    print(*errors, sep='\n', file=sys.stderr)
    sys.exit(1)
try:
    promote(OUT, DEST)
except (ValueError, OSError) as error:
    parser.error(str(error))
finally:
    staging.cleanup()
print(f"built {len(PAGES)-len(outlets)} site pages and {len(outlets)} outlet pages -> {DEST} (today={TODAY})")
