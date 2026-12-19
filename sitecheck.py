#!/usr/bin/env python3
"""Reject prohibited wording anywhere in public copy. No source exemptions."""
import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import unicodedata


BANNED = re.compile(
    r'(?<![^\W_])(?:'
    r'(?:gen(?:erative)?[\s_–—-]*)?a[.\s_-]*i|openai|generated|assistant|'
    r'llms?|large[\s_-]+language[\s_-]+models?|artificial[\s_-]+intelligence|'
    r'machine[\s_-]+learning|chat[\s_-]*bots?|(?:chat[\s_-]*)?gpt(?:[0-9]+[a-z]?)?'
    r')(?![^\W_])', re.I,
)
PUBLIC_TEXT = {'.html', '.json', '.js', '.ics', '.css', '.svg', '.xml', '.txt'}


def violations(text):
    text = unicodedata.normalize('NFKC', text)
    text = re.sub(r'[\u200b-\u200d\ufeff]', '', text)
    for match in BANNED.finditer(text):
        yield ' '.join(text[max(0, match.start() - 50):match.end() + 50].split())


class PageCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.copy = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        if tag in {'br', 'p', 'div', 'section', 'article', 'li', 'td', 'tr', 'h1', 'h2', 'h3'}:
            self.copy.append(' ')
        for name, value in attrs:
            self.errors.extend(violations(name))
            if value:
                self.errors.extend(violations(value))

    def handle_data(self, data):
        self.errors.extend(violations(data))
        self.copy.append(data)

    def handle_comment(self, data):
        self.errors.extend(violations(data))


def check_html(markup):
    page = PageCheck()
    page.feed(markup)
    page.close()
    # A term may also be split across several inline tags.
    return page.errors or list(violations(''.join(page.copy)))


def json_errors(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from violations(key)
            yield from json_errors(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from json_errors(item)
    elif isinstance(value, str):
        yield from violations(value)


def file_errors(path):
    text = path.read_text(encoding='utf-8')
    suffix = path.suffix.lower()
    if suffix == '.html':
        yield from check_html(text)
    elif suffix == '.json':
        # Inspect every key and value, even if a later key shadows a field.
        yield from json_errors(json.loads(text, object_pairs_hook=list))
    elif suffix == '.ics':
        # read_text normalizes CRLF. Unfold before scanning escaped fields.
        text = re.sub(r'\n[ \t]', '', text)
        yield from violations(re.sub(r'\\[nN]', '\n', text))
    else:
        yield from violations(text)


def check_site(output):
    output = Path(output)
    if not output.is_dir():
        yield f'{output}: output directory does not exist'
        return
    found = False
    for path in sorted(output.rglob('*')):
        if path.suffix.lower() in PUBLIC_TEXT and path.is_file():
            found = True
            try:
                for snippet in dict.fromkeys(file_errors(path)):
                    yield f'{path}: prohibited wording in {snippet!r}'
            except (OSError, ValueError) as error:
                yield f'{path}: cannot check file: {error}'
    if not found:
        yield f'{output}: no public artifacts to check'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('dist'))
    output = parser.parse_args().out
    errors = list(check_site(output))
    if errors:
        print(*errors, sep='\n', file=sys.stderr)
        return 1
    print(f'Editorial check passed for {output}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
