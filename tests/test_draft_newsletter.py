"""Exercise issue generation entirely offline, always writing into temporary directories."""
import datetime as dt
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import draft_newsletter as draft
from sitecheck import violations


ROOT = Path(__file__).resolve().parents[1]
DAY = dt.date(2026, 12, 31)


def outlet(name, **changes):
    return {
        "name": name, "verification": "outlet_page_fetched", "bundle_verified": True,
        "last_checked": DAY.isoformat(), "status": "open", "pays": "CAD $100 for reviews",
        "pays_source": "outlet", "pitch_guidelines_url": "https://example.org/pitch", **changes,
    }


def call(name, **changes):
    return {
        "id": name, "outlet": name, "title": f"{name} reviews",
        "last_checked": DAY.isoformat(), "opens": None, "deadline": None,
        "pay": "CAD $50 per review", "details": "Pitch first. No generative AI.",
        "link": f"https://example.org/{name}", **changes,
    }


def render(calls, outlets=None):
    if outlets is None:
        outlets = [outlet(c["outlet"]) for c in calls]
    return draft.render_draft("010", DAY, outlets, {"calls": calls, "watch": []})


class DraftTest(unittest.TestCase):
    def test_sections_deadline_boundaries_and_source_terms(self):
        calls = [
            call("Later", deadline="2027-01-07"),
            call("Future", opens="2027-01-01", deadline="2027-01-03"),
            call("Soon", deadline="2027-01-06"),
            call("Rolling"),
            call("Today", opens="2026-12-31", deadline="2026-12-31"),
            call("Ended", deadline="2026-12-30"),
        ]
        result = render(calls)
        self.assertEqual(result, render(calls[::-1]))
        self.assertTrue(result.startswith("Hello,"))
        self.assertIn("Open Calls #010", result)
        headings = ["## Closing soon", "Today reviews", "Soon reviews", "## Open now",
                    "Later reviews", "Rolling reviews", "## Coming up", "Future reviews",
                    "## Closed or narrowed", "1 listed deadline passed", "The Pitchboard · https://"]
        positions = [result.index(text) for text in headings]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("opens 1 Jan 2027, deadline 3 Jan 2027", result)
        self.assertIn("Pitch first. CAD $50 per review. *Checked 31 Dec 2026.*", result)
        self.assertNotIn("Ended", result)
        self.assertFalse(list(violations(result)))
        self.assertIn("AI", calls[0]["details"])  # original notes stay intact

    def test_unconfirmed_or_closed_calls_cannot_reappear_as_open_outlets(self):
        calls = [
            call("Yesterday", last_checked="2026-12-30"),
            call("Tomorrow", last_checked="2027-01-01"),
            call("Closed", status="closed"),
            call("Expired", status="expired"),
            call("Flagged", verified=False),
            call("Excerpt", verification="outlet_page_search_excerpt"),
            call("Ambiguous", details="The dates on the page overlap."),
            call("StaleWindow", opens="2027-01-02", last_checked="2026-12-28"),
            call("NoPrimary"), call("Shut"),
        ]
        outlets = [outlet(c["outlet"]) for c in calls[:-2]]
        outlets += [outlet("NoPrimary", bundle_verified=False), outlet("Shut", status="closed")]
        body = render(calls, outlets)
        for record in calls:
            self.assertNotIn(record["outlet"] + " reviews", body)
            self.assertNotIn(f"**{record['outlet']}.**", body)
        self.assertNotIn("example.org", body)

    def test_open_outlets_require_current_primary_guidelines_and_pay(self):
        body = render([], [
            outlet("Ready", status="pitch-first"), outlet("Old", last_checked="2026-12-30"),
            outlet("ThirdParty", verification="third_party_only"), outlet("Indirect", pays_source="nbcc"),
            outlet("Watch", status="periodic-calls"), outlet("NoLink", pitch_guidelines_url=None),
        ])
        self.assertIn("**Ready.** Pitch first. CAD $100 for reviews.", body)
        self.assertEqual(body.count("https://example.org/pitch"), 1)

    def test_watch_conflict_disqualifies_an_otherwise_fresh_call(self):
        calls = {"calls": [call("Page")],
                 "watch": [{"outlet": "Page", "note": "Conflicting windows on the page."}]}
        self.assertNotIn("Page reviews", draft.render_draft("010", DAY, [outlet("Page")], calls))

    def test_removes_whole_sponsor_blocks_and_owner_markers(self):
        copy = ("A [OWNER] [Owner: add voice] [OWNER — rewrite] [SPONSORED: slot unsold]\n"
                "## Sponsor slot\n[SPONSORED: Placeholder]\nunsold\n## Next\nB\n"
                "[SPONSOR]private copy[/SPONSOR]\n<!-- BEGIN SPONSOR -->more private copy<!-- END SPONSOR -->")
        body = render([call("Clean", details=copy)])
        self.assertIn("## Next\nB", body)
        for text in ("sponsor", "owner", "private", "unsold", "placeholder", "rewrite"):
            self.assertNotIn(text, body.lower())

    def test_rejects_leftover_placeholders_and_nonpolicy_wording(self):
        for text in ("[OWNER: incomplete", "{{insert}}", "TODO", "TBD", "[INSERT COPY]",
                     "placeholder", "ChatGPT", "Made with GenAI"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                render([call("Copy", details=text)])

    def test_cli_preview_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "issue-010.md"
            outlets, calls, _ = draft.load_data()
            as_of = max([calls["updated"]] +
                        [r["last_checked"] for r in outlets + calls["calls"]])
            cmd = [sys.executable, str(ROOT / "scripts/draft_newsletter.py"),
                   "--issue", "010", "--as-of", as_of, "--out", str(path)]
            preview = subprocess.run([*cmd, "--dry-run"], text=True, capture_output=True, check=True)
            self.assertFalse(path.exists())
            self.assertIn("## Closing soon", preview.stdout)
            self.assertFalse(list(violations(preview.stdout)))
            subprocess.run(cmd, text=True, capture_output=True, check=True)
            self.assertEqual(path.read_text(), preview.stdout)
            path.write_text("Owner edits")
            result = subprocess.run(cmd, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("refusing to overwrite", result.stderr)
            self.assertEqual(path.read_text(), "Owner edits")

    def test_directory_output_is_local_only(self):
        with tempfile.TemporaryDirectory() as temp, patch("socket.socket.connect") as connect, \
                patch("subprocess.Popen") as process, patch("sys.stdout"):
            draft.main(["--issue", "010", "--as-of", "2099-12-31", "--out", temp])
            self.assertTrue((Path(temp) / "issue-010.md").is_file())
            connect.assert_not_called()
            process.assert_not_called()

    def test_invalid_source_prevents_output(self):
        data = draft.load_data()
        data[1]["calls"][0]["deadline"] = "2026-11-31"
        with tempfile.TemporaryDirectory() as temp, patch.object(draft, "load_data", return_value=data):
            path = Path(temp) / "draft.md"
            with self.assertRaises(SystemExit), patch("sys.stderr"):
                draft.main(["--issue", "010", "--as-of", "2026-12-20", "--out", str(path)])
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
