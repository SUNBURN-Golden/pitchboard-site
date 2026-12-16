"""Editorial checks shared by the static build and its tests."""
from html.parser import HTMLParser
import json
import re

BANNED = re.compile(
    r'\b(?:AI|generated|assistant|LLM|artificial\s+intelligence|machine\s+learning|chatbot|GPT)\b',
    re.I,
)
# Require a policy cue, not just a topic like "writing" or "work".
POLICY = re.compile(
    r'\b(?:no|not|never|bans?|banned|prohibit(?:s|ed)?|reject(?:s|ed)?|disclos(?:e[ds]?|ure)|'
    r'accept(?:s|ed)?|allowed|strictly|categorically|at any stage|training)\b', re.I,
)
URL = re.compile(r'https?://[^\s<>"\']+', re.I)
BREAK = re.compile(r'(?<=[.!?])\s+|[;,:]\s+|\s+[—–]\s+')


def clauses(text):
    return (part.strip() for part in BREAK.split(URL.sub(' ', text)))


def policy_sentences(outlets, calls):
    notes = [row.get('notes') for row in outlets]
    notes.extend(row.get('details') for row in calls['calls'])
    notes.extend(row.get('note') for row in calls['watch'])
    return {part for note in notes if note for part in clauses(note)
            if BANNED.search(part) and POLICY.search(part)}


def violations(text, allowed=()):
    for part in clauses(text):
        if part not in allowed:
            for match in BANNED.finditer(part):
                yield part[max(0, match.start() - 60):match.end() + 60]


class PageCheck(HTMLParser):
    def __init__(self, allowed):
        super().__init__()
        self.allowed = allowed
        self.in_note = False
        self.errors = []

    def handle_starttag(self, tag, attrs):
        # Only the direct, escaped text of the three marked fields is eligible.
        self.in_note = 'data-policy-source' in dict(attrs)
        for name, value in attrs:
            if value and name in ('content', 'title', 'alt', 'aria-label', 'placeholder',
                                  'value', 'data-label'):
                self.errors.extend(violations(value))

    def handle_endtag(self, tag):
        self.in_note = False

    def handle_data(self, data):
        self.errors.extend(violations(data, self.allowed if self.in_note else ()))


def check_html(html, allowed):
    page = PageCheck(allowed)
    page.feed(html)
    page.close()
    return page.errors


def json_errors(value, allowed, field=None):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from json_errors(item, allowed, key)
    elif isinstance(value, list):
        for item in value:
            yield from json_errors(item, allowed, field)
    elif isinstance(value, str):
        yield from violations(value, allowed if field == 'notes' else ())


# Quoted strings and template literals in the site's plain scripts. Skip comments.
JS_TOKEN = re.compile(r"""//[^\n]*|/\*.*?\*/|(['"`])((?:\\.|(?!\1).)*)\1""", re.S)


def file_errors(path, allowed):
    text = path.read_text(encoding='utf-8')
    if path.suffix == '.html':
        yield from check_html(text, allowed)
    elif path.suffix == '.json':
        yield from json_errors(json.loads(text), allowed if path.name == 'outlets.json' else ())
    elif path.suffix == '.js':
        for token in JS_TOKEN.finditer(text):
            if token[1]:
                yield from violations(token[2])
    elif path.suffix == '.ics':
        # Undo line folding and escaping before checking the calendar fields.
        for line in text.replace('\n ', '').splitlines():
            line = line.replace(r'\;', ';').replace(r'\,', ',')
            for field in line.split(r'\n'):
                yield from violations(field, allowed if field.startswith('Details: ') else ())


def check_site(output, outlets, calls):
    allowed = policy_sentences(outlets, calls)
    for path in output.rglob('*'):
        if path.suffix in {'.html', '.json', '.js', '.ics'} and path.is_file():
            for snippet in file_errors(path, allowed):
                yield f'{path}: {snippet}'
