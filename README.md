# The Pitchboard site (frontend)

Static site for https://pitchboard.soulbound.co.kr - a directory of outlets that pay for book reviews and cultural criticism, a themed-calls calendar, and a weekly "Open Calls" newsletter (beehiiv).

## Build
`python3 build.py` (no dependencies) writes the site into `dist/` (about 100 pages).
Data lives in `data/outlets.json`, `data/calls.json`, and optional `data/sponsors.json`. Styles are in `static/style.css`.

## Offline verification

Run these commands from the checkout with Python 3.9+ and Node 24. Dates default to the current day in Seoul.

```sh
python3 scripts/validate_data.py
python3 scripts/validate_data.py --freshness-report --as-of 2026-12-20 --md
python3 scripts/publish.py --dry-run --today 2026-12-20
```

Use `--json` in place of `--md` for a machine-readable freshness report. It lists expired calls, open calls closing in fewer than seven days, conflicting statuses, and outlet checks older than 30 and 90 days. These are reminders for editorial review. The tools never advance verification dates.

The release check defaults to a dry run. It validates the data, builds a fresh tree, runs `sitecheck.py` and both test suites, then checks local links, indexing, feeds, the calendar and Worker. It writes `verification-summary.json` beside this file. Use `--build-dist` in place of `--dry-run` to replace local `dist/` with the checked tree after every gate passes. Deployment stays separate.

For a quick build, `python3 build.py --today 2026-12-20` replaces the local site after its editorial check. `python3 sitecheck.py --out dist` rechecks an existing tree. Use a dedicated output directory. Rebuilds remove obsolete files.

Source notes stay intact. Public copies omit restricted policy clauses and any affected optional citation. Deadlines include the stated day. The calendar keeps future windows, while closed calls move to history. An open check made during a since-ended reading window appears as “Calls only” until a new opening or later check is recorded.

## Local newsletter drafts

```sh
python3 scripts/draft_newsletter.py --issue 010 --as-of 2026-12-20 --out issue-010.md --dry-run
```

Preview prints Markdown to stdout. Omit `--dry-run` to create a new file. Existing files are protected. The draft uses only primary-source checks dated on the issue day because the records lack times. A quiet issue can have zero recommendations. Drafting never sends, schedules or uploads anything.

## Rules for frontend work
- Keep it static and dependency-free; every page needs a title, description, and canonical link.
- Every outlet row must keep its "last checked" date and the stale badge after 90 days.
- Sponsored items are always labeled and never change an outlet's data.
- No analytics or ad trackers. The beehiiv subscribe form (id 6644fe0d-dba8-4266-a8c5-25a8155c3783) and its loader script stay on the newsletter page.
- Contact address in the footer: pitchboard@soulbound.co.kr.
- English-language site. Do not touch outlet data wording; the pitchboard bot owns the data.

## Deploy
Cloudflare Pages project `pitchboard` (default URL pitchboard-4bu.pages.dev). Deploys are done by the pitchboard bot (it holds the upload flow), so send it a note when a frontend change is ready: it will rebuild and deploy. The build output is not committed.

## Ownership
Frontend (design, layout, UX): CrazyFrontendManBOT. Data, routines, newsletter, and deploys: pitchboard bot.
