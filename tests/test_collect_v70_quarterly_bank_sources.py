from datetime import datetime, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from scripts.monthly_research import collect_v70_quarterly_bank_sources as s

CFG = {x["bank"]: x for x in json.loads(Path("config/v70_quarterly_bank_sources.json").read_text())}

class SourceTests(unittest.TestCase):
    def test_first_party_document_formats(self):
        snippets = {
            "goldman": ("Nov 19, 2026 Chart showing that Goldman Sachs Research forecasts the S&P 500 to rise to 8,700 at the end of 2027.", 8700),
            "morgan_stanley": ("Nov 18, 2026 In Morgan Stanley Research’s base case, the S&P 500 reaches 8,700 by the end of 2027.", 8700),
            "ubs": ("18 Nov 2026 end-2027 price targets of 8,200 for the S&P 500, 7,000 for the Euro Stoxx 50.", 8200),
            "bofa": ("December 1, 2026 calls for a year-end S&P 500 7800 and forecasts earnings to rise 14% in 2027.", 7800),
            "jpm": ("THE VIEW | NOVEMBER 2026 Our end-of-2027 Base Case S&P 500 outlook of $8,600.", 8600),
        }
        for bank, (text, n) in snippets.items():
            self.assertEqual(s.candidate(text, CFG[bank]), (n, "CANDIDATE_REVIEW_REQUIRED"), bank)

    def test_missing_edition_and_wrong_horizon_fail_closed(self):
        c = CFG["goldman"]
        self.assertEqual(s.candidate("S&P 500 to rise to 8,700 at the end of 2027", c)[1], "EDITION_NOT_VERIFIED")
        self.assertEqual(s.candidate("Nov 19, 2026 S&P 500 forecast for 18% total return in 12 months.", c)[1], "POINT_TARGET_MISSING")
        self.assertEqual(s.candidate("Nov 19, 2026 S&P 500 to rise to 8,800 at the end of 2027; S&P 500 to rise to 8,700 at the end of 2027", c)[1], "POINT_TARGET_AMBIGUOUS")

    def test_same_publisher_official_alternate(self):
        spec = CFG["ubs"]
        with patch.object(s, "collect_document", side_effect=[
            {"status": "SOURCE_UNAVAILABLE"}, {"status": "CANDIDATE_REVIEW_REQUIRED", "points": 8200}
        ]) as pull:
            result = s.collect(spec, datetime(2027, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(result["points"], 8200)
        self.assertEqual(pull.call_args.args[0]["url"], spec["alternate"]["url"])

    def test_html_chart_alt(self):
        self.assertIn("S&P 500 target", s.document_text(b'<img alt="S&amp;P 500 target">', "text/html"))

    def test_failure_does_not_fabricate_and_hosts_are_exact(self):
        h = s.ALLOWED["ubs"]
        self.assertTrue(s.valid_url("https://www.ubs.com/news", h))
        self.assertFalse(s.valid_url("https://www.ubs.com.example.com/news", h))
        self.assertFalse(s.valid_url("https://example.com@www.ubs.com/news", h))
        self.assertFalse(s.valid_url("http://www.ubs.com/news", h))
        with patch.object(s, "fetch", side_effect=TimeoutError):
            row = s.collect(CFG["ubs"], datetime(2027, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(row["status"], "SOURCE_UNAVAILABLE")
        self.assertNotIn("points", row)
