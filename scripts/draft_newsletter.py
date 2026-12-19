#!/usr/bin/env python3
"""Compose a local Markdown draft using same-day primary source checks. No delivery."""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from editorial_data import call_phase, iso_date, pay_status, public_records
from scripts.validate_data import load_data, validate_data
from sitecheck import violations


# Previous issues use a Markdown section and bracketed instructions. Remove the
# whole sponsor section, including its body, before checking the remaining copy.
SPONSOR_SECTION = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+|\*\*)sponsor(?:ed|ship)?\b.*?(?=^#{1,6}\s|^---\s*$|\Z)",
    re.I | re.M | re.S,
)
SPONSOR_BLOCK = re.compile(
    r"(?:<!--|\[)\s*(?:begin\s+|start\s+)?sponsor(?:ed|ship)?(?:\s+(?:start|begin))?\s*(?:-->|\])"
    r".*?(?:<!--|\[)\s*(?:(?:/|end\s+)sponsor(?:ed|ship)?|sponsor(?:ed|ship)?\s+end)\s*(?:-->|\])",
    re.I | re.S,
)
INSTRUCTION = re.compile(r"\[\s*(?:owner|sponsor(?:ed|ship)?)\b[^\]]*\]", re.I)
UNFINISHED = re.compile(
    r"\b(?:TODO|TBD|FIXME|TK|XXX|placeholder|lorem ipsum|sponsor slot|slot unsold)\b|"
    r"(?:\[|<!--|<)\s*/?\s*(?:owner|sponsor(?:ed|ship)?|insert|add|fill)\b|"
    r"\{\{|\}\}|<!--", re.I,
)
UNCERTAIN = re.compile(
    r"\b(?:unverified|unconfirmed|uncertain|conflicting windows|contradictory|"
    r"dates (?:on the page )?overlap)\b", re.I,
)


def clean_copy(text):
    text = SPONSOR_SECTION.sub("", text)
    text = SPONSOR_BLOCK.sub("", text)
    return INSTRUCTION.sub("", text).strip()


def check_copy(text):
    if UNFINISHED.search(text):
        raise ValueError("draft contains a placeholder or unfinished copy")
    if any(violations(text)):
        raise ValueError("draft contains prohibited editorial wording")


def required_copy(text):
    cleaned = clean_copy(text).rstrip(".")
    if not cleaned:
        raise ValueError("missing newsletter title or pay terms after removing instructions")
    return cleaned


def date_label(value):
    date = iso_date(value)
    return f"{date.day} {date:%b %Y}"


def primary(outlet):
    return (outlet["verification"] == "outlet_page_fetched"
            and outlet.get("bundle_verified") is True
            and outlet["status"] in {"open", "pitch-first", "periodic-calls"})


def confirmed(call, outlet, as_of):
    # A date alone cannot prove yesterday's check was within 24 hours.
    # Use the call's own date and terms, never a more recent directory date.
    return (primary(outlet) and iso_date(call["last_checked"]) == as_of
            and call.get("status", "open") in {"open", "upcoming", "rolling"}
            and call.get("verified", True) is True
            and call.get("verification", "outlet_page_fetched") in ("verified", "outlet_page_fetched")
            and not UNCERTAIN.search(call["details"]))


def call_item(call, upcoming=False):
    title = required_copy(call["title"])
    if upcoming:
        title += ", opens " + date_label(call["opens"])
    if call["deadline"]:
        title += ", deadline " + date_label(call["deadline"])
    terms = required_copy(call["pay"])
    details = clean_copy(call["details"])
    return (f"- **{title}.** {details + ' ' if details else ''}{terms}. "
            f"*Checked {date_label(call['last_checked'])}.* → {call['link']}")


def render_draft(issue, as_of, outlets, calls):
    outlets, calls = public_records(outlets, calls)
    by_name = {o["name"]: o for o in outlets}
    uncertain = {w["outlet"] for w in calls["watch"] if UNCERTAIN.search(w["note"])}
    closing, active, upcoming = [], [], []
    expired = 0
    for call in calls["calls"]:
        phase = call_phase(call, as_of)
        deadline = iso_date(call["deadline"])
        if phase == "closed":
            if deadline and 1 <= (as_of - deadline).days <= 7:
                expired += 1
            continue
        if (call["outlet"] in uncertain or not confirmed(call, by_name[call["outlet"]], as_of)
                or (call.get("status") == "upcoming" and phase != "upcoming")):
            continue
        if phase == "upcoming":
            upcoming.append(call)
        elif deadline and (deadline - as_of).days < 7:
            closing.append(call)
        else:
            active.append(call)

    closing.sort(key=lambda c: (c["deadline"], c["id"]))
    active.sort(key=lambda c: (c["deadline"] or "9999-12-31", c["title"]))
    upcoming.sort(key=lambda c: (c["opens"], c["id"]))
    open_items = [call_item(c) for c in active]
    # Never resurrect a stale or closed call through its directory entry.
    with_calls = {c["outlet"] for c in calls["calls"]}
    for outlet in sorted(outlets, key=lambda o: o["name"]):
        if (outlet["name"] in with_calls or outlet["name"] in uncertain or not primary(outlet)
                or outlet["status"] not in {"open", "pitch-first"}
                or iso_date(outlet["last_checked"]) != as_of
                or not outlet.get("pitch_guidelines_url") or outlet.get("pays_source") != "outlet"
                or pay_status(outlet, as_of) != "verified"):
            continue
        method = "Pitch first" if outlet["status"] == "pitch-first" else "Open for pitches or submissions"
        terms = required_copy(outlet["pays"])
        open_items.append(f"- **{required_copy(outlet['name'])}.** {method}. {terms}. "
                          f"*Checked {date_label(outlet['last_checked'])}.* → {outlet['pitch_guidelines_url']}")

    summary = (f"{expired} listed deadline{'s' if expired != 1 else ''} passed in the last seven days."
               if expired else "No listed deadlines passed in the last seven days.")
    if closing:
        intro = f"The next deadline is {date_label(closing[0]['deadline'])}."
    elif open_items or upcoming:
        intro = "Here are the openings we could confirm this week."
    else:
        intro = "We have no openings with a fresh check to share this week."
    sections = [
        "Hello,",
        f"Thanks for reading Open Calls #{issue} for {date_label(as_of.isoformat())}. {intro}",
        "## Closing soon",
        "\n\n".join(call_item(c) for c in closing) or "No confirmed calls are in their final week.",
        "## Open now",
        "\n".join(open_items) or "No other openings were confirmed for this issue.",
        "## Coming up",
        "\n".join(call_item(c, upcoming=True) for c in upcoming) or "No upcoming windows were confirmed.",
        "## Closed or narrowed",
        summary,
        "---",
        "Spotted a change or know a paying outlet we missed? Reply and let us know.",
        "See you next week.",
        "The Pitchboard · https://pitchboard.soulbound.co.kr",
    ]
    draft = clean_copy("\n\n".join(sections)) + "\n"
    check_copy(draft)
    return draft


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issue", required=True, metavar="NNN")
    parser.add_argument("--as-of", type=iso_date, required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--out", type=Path, help="new draft file or existing directory")
    parser.add_argument("--dry-run", action="store_true", help="preview Markdown on stdout only")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[0-9]{3}", args.issue) or args.issue == "000":
        parser.error("--issue must be a positive three-digit number")
    if not args.out and not args.dry_run:
        parser.error("provide --out or use --dry-run")
    try:
        outlets, calls, sources = load_data()
        errors = validate_data(outlets, calls, sources, args.as_of)
        if errors:
            raise ValueError("\n".join(errors))
        draft = render_draft(args.issue, args.as_of, outlets, calls)
        if args.dry_run:
            sys.stdout.write(draft)
        else:
            path = args.out / f"issue-{args.issue}.md" if args.out.is_dir() else args.out
            with path.open("x", encoding="utf-8") as output:
                output.write(draft)
            print(f"Created local draft {path}")
    except FileExistsError:
        parser.error(f"refusing to overwrite existing draft {path}")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
