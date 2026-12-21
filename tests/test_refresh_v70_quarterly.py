import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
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

    def test_formal_snapshot_waits_for_new_quarter_then_fills_five_without_history_changes(self):
        official = json.loads(Path("data/v70_quarterly_approved_inputs.json").read_text(encoding="utf-8"))
        prepared = official["bank_forecasts"]
        self.assertEqual(q.apply(self.rows, {**official, "observations": [], "realized_returns": []},
                                 self.cutoff, WeekdayCalendar()), (self.rows, 0, 0))
        self.obs["baseline"]["sp500_close"] = 8000
        self.obs["banks"] = dict.fromkeys(q.BANKS)
        result, added, filled = q.apply(self.rows, {**self.manifest, "bank_forecasts": prepared},
                                        self.cutoff, WeekdayCalendar())
        self.assertEqual((added, filled), (1, 1))
        self.assertEqual(result[0], self.rows[0])
        self.assertEqual(result[-1]["五家機構原始缺值數"], "0")
        self.assertEqual(result[-1]["摩根大通_原始隱含報酬_pct"], "2.500000")
        self.assertEqual(result[-1]["高盛_原始隱含報酬_pct"], "8.750000")

    def test_formal_snapshot_cannot_leak_to_the_next_quarter(self):
        snapshot = {"observation_quarter": "2027-Q1", "banks": {
            k: {**self.e, "target": 110, "target_date": "2027-12-31"} for k in q.BANKS}}
        changed = {**self.obs, "observation_date": "2027-04-01", "banks": dict.fromkeys(q.BANKS),
                   "baseline": {**self.obs["baseline"], "source_date": "2027-04-01"}}
        rows, _, _ = q.apply(self.rows, {"bank_forecasts": [snapshot], "observations": [changed],
                                       "realized_returns": []}, date(2027, 4, 2), WeekdayCalendar())
        self.assertEqual(rows[-1]["五家機構原始缺值數"], "5")
        with self.assertRaisesRegex(ValueError, "duplicate approved"):
            q.bank_forecasts_by_quarter([snapshot, snapshot])

    def test_independent_bank_revision_and_monthly_macro_do_not_rewrite_history(self):
        from copy import deepcopy
        formal = json.loads(Path("data/v70_quarterly_approved_inputs.json").read_text(encoding="utf-8"))
        opening = q.monthly_snapshot(self.rows, formal, date(2026, 12, 3))
        self.assertEqual(len(opening["banks"]), 5)
        self.assertEqual(opening["macro"]["kind"], "last_verified_quarter")
        original = deepcopy(self.rows)
        manifest = {**formal, "monthly_revisions": [{"as_of": "2027-02-01",
            "banks": {"jpm": {**self.e, "source_date": "2027-02-01",
                              "target": 8300, "target_date": "2027-12-31"}},
            "macro_safe": self.obs["macro_safe"]}]}
        early = q.monthly_snapshot(self.rows, manifest, date(2027, 1, 31))
        self.assertEqual(early, opening)
        live = q.monthly_snapshot(self.rows, manifest, date(2027, 2, 1))
        self.assertEqual(live["banks"]["jpm"]["points"], "8300.000000")
        self.assertEqual(live["banks"]["goldman"], opening["banks"]["goldman"])
        self.assertEqual(live["macro"]["date"], "2027-02-01")
        self.assertEqual(live["macro"]["kind"], "monthly_original_method")
        self.assertEqual(live["macro"]["slope"], "-12.026524")
        self.assertIn("m06", live["macro"]["neutral_slots"])
        self.assertEqual(live["macro"]["measured_count"] + len(live["macro"]["neutral_slots"]), 22)
        self.assertEqual(live["macro"]["indicator_count"], 22)
        self.assertEqual(self.rows, original)
        manifest["monthly_revisions"][0]["banks"]["other"] = manifest["monthly_revisions"][0]["banks"]["jpm"]
        with self.assertRaisesRegex(ValueError, "only accept the original five"):
            q.monthly_snapshot(self.rows, manifest, date(2027, 2, 1))

    def test_one_authorized_source_updates_independently_and_survives_outage(self):
        formal = json.loads(Path("data/v70_quarterly_approved_inputs.json").read_text())
        config = json.loads(Path("config/v70_quarterly_bank_sources.json").read_text())
        jpm = next(x for x in config if x["bank"] == "jpm")
        config = [{**jpm, "published_by": "2026-12-03"}]
        cutoff = date(2026, 12, 3)
        opening = q.monthly_snapshot(self.rows, formal, cutoff)
        candidate = {"bank":"jpm", "status":"SECONDARY_REVIEW_REQUIRED", "points":8250,
                     "target_date":"2027-12-31", "published_by":"2026-12-03",
                     "publication_date_precision":"day", "source_kind":jpm["source_kind"],
                     "source_sha256":"a"*64, "source_url":jpm["url"]}
        merged = q.merge_source_targets(opening, {"forecasts":[candidate]}, None, cutoff, config)
        self.assertEqual(merged["banks"]["jpm"]["points"], "8250.000000")
        self.assertEqual(merged["banks"]["goldman"]["points"], "8700.000000")
        retry = q.merge_source_targets(q.monthly_snapshot(self.rows, formal, cutoff),
                                       {"forecasts":[{**candidate, "source_url":"https://example.com"}]},
                                       merged, cutoff, config)
        self.assertEqual(retry, merged)
        disagree = q.merge_source_targets(retry, {"forecasts":[{**candidate, "points":8300}]},
                                          merged, cutoff, config)
        self.assertEqual(disagree["banks"]["jpm"]["points"], "8250.000000")

    def test_render_in_existing_page_format(self):
        rows, _, _ = q.apply(self.rows, self.manifest, self.cutoff, WeekdayCalendar())
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            manifest = json.loads(Path("data/v70_quarterly_approved_inputs.json").read_text())
            live = q.monthly_snapshot(rows, manifest, self.cutoff)
            (out / q.LIVE_QUARTERLY).write_text(json.dumps(live, ensure_ascii=False), encoding="utf-8")
            q.charts(rows, out, monthly=live)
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
                    self.assertIn('id="v70-quarterly-monthly"', rendered)
                    # Rendering must follow the latest approved vintage at this cutoff.
                    jpm = live["banks"]["jpm"]
                    self.assertLessEqual(date.fromisoformat(jpm["source_date"]), self.cutoff)
                    expected_points = format(Decimal(jpm["points"]), ",.0f")
                    self.assertIn(f"摩根大通：{expected_points} 點", rendered_sections[version])
                    for asset in q.RESEARCH_CHARTS:
                        self.assertIn(f'v70-research-charts/{asset}', rendered)
            self.assertEqual(rendered_sections["education"], rendered_sections["engineering"])
            self.assertEqual(files["education"], files["engineering"])
