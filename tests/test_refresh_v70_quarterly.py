import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from scripts.monthly_research import refresh_v70_quarterly as q

class WeekdayCalendar:
    def date_to_session(self, s, direction):
        from datetime import datetime
        d = date.fromisoformat(s)
        while d.weekday() >= 5 or d == date(2027, 1, 1):
            d += timedelta(days=1)
        return datetime.combine(d, datetime.min.time())

class RefreshTests(unittest.TestCase):
    def setUp(self):
        with (q.QUARTERLY_RESEARCH_DIR / q.QUARTERLY_DATA).open(encoding="utf-8-sig", newline="") as f:
            self.rows = list(csv.DictReader(f))
        self.rows = [r for r in self.rows if r[q.OBS] <= "2026-10-01"]
        self.rows[-1].update({q.STATE: "未成熟", q.RET: "", q.CLOSE: ""})
        self.e = {"source_url": "https://example.com/evidence", "source_date": "2027-01-04", "approval_ref": "test fixture"}
        self.obs = {"observation_date": "2027-01-04", "baseline": {**self.e, "sp500_close": 100},
                    "macro_safe": {**self.e, "method": q.score_method.METHOD,
                                   "indicators": {**dict.fromkeys(q.score_method.ITEMS), "m07": {**self.e, "value": 20}}},
                    "banks": dict.fromkeys(q.BANKS)}
        self.obs["banks"]["goldman"] = {**self.e, "target": 110, "target_date": "2027-12-31"}
        self.ret = {**self.e, "observation_date": "2026-10-01", "closing_date": "2027-01-04",
                    "start_close": 100, "end_close": 103, "publication_rights_ref": "test rights"}
        self.manifest = {"observations": [self.obs], "realized_returns": [self.ret]}
        self.cutoff = date(2027, 1, 5)

    def test_close_gate_allows_same_session_after_publication_buffer(self):
        class Cal:
            def is_session(self, day):
                return day == "2027-01-04"
            def session_close(self, day):
                return datetime(2027, 1, 4, 21, 0, tzinfo=timezone.utc)
        self.assertEqual(q.last_closed_observation(datetime(2027, 1, 4, 21, 29, tzinfo=timezone.utc), Cal()), date(2027, 1, 3))
        self.assertEqual(q.last_closed_observation(datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc), Cal()), date(2027, 1, 4))
        self.assertEqual(q.last_closed_observation(datetime(2027, 1, 1, 22, 0, tzinfo=timezone.utc), Cal()), date(2026, 12, 31))

    def test_empty_and_not_yet_closed(self):
        empty = {"observations": [], "realized_returns": []}
        self.assertEqual(q.apply(self.rows, empty, self.cutoff, WeekdayCalendar()), (self.rows, 0, 0))
        self.assertEqual(q.apply(self.rows, self.manifest, date(2027, 1, 1), WeekdayCalendar()), (self.rows, 0, 0))

    def test_new_quarter_maturity_and_idempotence(self):
        rows, n, m = q.apply(self.rows, self.manifest, self.cutoff, WeekdayCalendar())
        self.assertEqual((n, m), (1, 1))
        self.assertEqual(rows[-2][q.RET], "3.000000")
        self.assertEqual(rows[-1][q.MACRO], "50.000000")
        self.assertEqual(rows[-1][q.MACRO_DIFF], "-15.571184")
        self.assertEqual(rows[-1]["五家機構原始缺值數"], "4")
        self.assertEqual(q.apply(rows, self.manifest, self.cutoff, WeekdayCalendar()), (rows, 0, 0))

    def test_historical_quarter_interval_not_raw_delta(self):
        got = q.quarterly_slope(Decimal("66.20"), Decimal("72.95"), date(2026, 10, 1), date(2026, 7, 1))
        self.assertEqual(q.fmt(got), "-6.699558")

    def test_reject_bad_evidence_rights(self):
        self.ret["publication_rights_ref"] = ""
        with self.assertRaisesRegex(ValueError, "redistribution"):
            q.apply(self.rows, self.manifest, self.cutoff, WeekdayCalendar())
        self.obs["banks"]["goldman"]["source_date"] = "2027-01-05"
        with self.assertRaisesRegex(ValueError, "dated evidence"):
            q.apply(self.rows, self.manifest, self.cutoff, WeekdayCalendar())

    def test_render_in_existing_page_format(self):
        rows, _, _ = q.apply(self.rows, self.manifest, self.cutoff, WeekdayCalendar())
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            q.charts(rows, out)
            with (q.QUARTERLY_RESEARCH_DIR / q.QUARTERLY_CONSENSUS).open(encoding="utf-8-sig", newline="") as f:
                consensus = csv.DictReader(f).fieldnames
            q.write_table(out / q.QUARTERLY_DATA, list(rows[0]), rows)
            q.write_table(out / q.QUARTERLY_CONSENSUS, consensus, rows)
            repo = Path(__file__).resolve().parents[1]
            templates = {
                "education": repo / "系統工程/總經V70/教育版/V70-3-27-education-candidate.html",
                "engineering": repo / "系統工程/總經V70/V70-3-27_工程版_瀏覽統計候選版.html",
            }
            rendered_sections, files = {}, {}
            expected = set(q.RESEARCH_CHARTS) | {q.QUARTERLY_DATA, q.QUARTERLY_CONSENSUS}
            for version, template in templates.items():
                with self.subTest(version=version):
                    staged, _ = q.copy_research_charts(out / version, out)
                    files[version] = {p.name: p.read_bytes() for p in staged.iterdir()}
                    self.assertEqual(set(files[version]), expected)
                    rendered = q._quarterly_chart_markup(template.read_text(encoding="utf-8"), out)
                    first = rendered.index('<section id="v703-research-charts"')
                    last = rendered.index("</section>", first)
                    rendered_sections[version] = rendered[first:last]
                    self.assertIn("完整逐季數值表（29 季）", rendered)
                    self.assertIn("2027-01-04", rendered)
                    for asset in q.RESEARCH_CHARTS:
                        self.assertIn(f'v70-research-charts/{asset}', rendered)
            self.assertEqual(rendered_sections["education"], rendered_sections["engineering"])
            self.assertEqual(files["education"], files["engineering"])
