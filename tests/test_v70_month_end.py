from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.monthly_research import v70_month_end as m


def score(day, value, run=None, status="FORMAL_VALID", version="formal-v1"):
    return {"observation_date": day, "run_timestamp_utc": run or day + "T08:00:00Z",
            "feed_asof_utc": day + "T07:59:00Z", "health_score": str(value),
            "score_status": status, "v70_version": version, "source_commit": "a" * 40,
            "feed_sha256": "b" * 64, "neutral_imputed_items": ""}


def event(published, points, end="2026-12-31"):
    return {"bank": "jpm", "target_date": end, "source_date": published,
            "points": str(points), "source_url": "https://example.com/dated-published-target"}


class MonthEndTests(unittest.TestCase):
    def test_no_lookahead_no_unfinished_month_and_no_manufactured_macro(self):
        data = [score("2026-09-29", 60), score("2026-09-30", 70, "2026-10-01T12:00:00Z"),
                score("2026-10-30", 61, status="RESEARCH_CANDIDATE"), score("2026-11-29", 62),
                score("2026-12-02", 80)]
        rows = m.build_rows(data, [event("2026-10-01", 8000)], date(2026, 12, 4))
        self.assertEqual([r["month_end"] for r in rows], ["2026-09-30", "2026-10-31", "2026-11-30"])
        self.assertEqual([r["macro_score"] for r in rows], ["60", "", "62"])
        self.assertEqual([r["macro_change_points"] for r in rows], ["", "", ""])
        self.assertEqual([r["jpm_target"] for r in rows], ["", "8000", "8000"])
        self.assertEqual(rows[-1]["jpm_status"], "carried_forward_no_new_release")
        self.assertEqual(rows[-1]["jpm_target_revision_points"], "")
        self.assertEqual(rows[-1]["jpm_implied_return_pct"], "")

    def test_november_new_york_close_not_shifted_by_taipei_archive_label(self):
        row = score("2026-12-01", "58.727", "2026-11-30T23:31:40Z")
        row["feed_asof_utc"] = "2026-11-30T23:29:40Z"
        older = score("2026-11-29", "58.574")
        table = m.build_rows([score("2026-10-31", "59.081"), older, row], [], date(2026, 12, 4))
        self.assertEqual(table[-1]["month_end"], "2026-11-30")
        self.assertEqual(table[-1]["macro_observation_date"], "2026-11-30")
        self.assertEqual(table[-1]["macro_taipei_archive_date"], "2026-12-01")
        self.assertEqual(table[-1]["macro_score"], "58.727")
        self.assertEqual(table[-1]["macro_change_points"], "-0.354")

    def test_target_revision_and_horizon_remain_distinct_from_implied_return(self):
        data = [score("2026-08-31", 60), score("2026-09-30", 58), score("2026-10-31", 62)]
        eve = [event("2026-08-20", 8000), event("2026-09-20", 8100),
               event("2026-10-20", 8700, "2027-12-31")]
        rows = m.build_rows(data, eve, date(2026, 10, 31),
                            closes={date(2026, 9, 30): (date(2026, 9, 30), 7500)})
        self.assertEqual(rows[1]["macro_change_points"], "-2")
        self.assertEqual(rows[1]["jpm_target_revision_points"], "100")
        self.assertEqual(rows[1]["jpm_implied_return_pct"], "8.0000")
        self.assertEqual(rows[2]["jpm_status"], "horizon_change")
        self.assertEqual(rows[2]["jpm_target_revision_points"], "")

    def test_no_delta_across_model_versions(self):
        rows = m.build_rows([score("2026-09-30", 60), score("2026-10-31", 71, version="v2")],
                            [], date(2026, 10, 31))
        self.assertEqual(rows[-1]["macro_change_points"], "")

    def test_five_year_window_with_missing_history_and_only_completed_months(self):
        rows = m.build_rows([score("2026-10-31", 59), score("2026-11-30", 58),
                             score("2026-12-01", 70)],
                            [], date(2026, 12, 4), window_months=60)
        self.assertEqual(len(rows), 60)
        self.assertEqual(rows[0]["month_end"], "2021-12-31")
        self.assertEqual(rows[-1]["month_end"], "2026-11-30")
        self.assertEqual(m.coverage(rows), (2, 1))
        self.assertEqual(rows[-3]["macro_status"], "no_verified_month_end_observation")
        self.assertEqual(rows[-3]["macro_score"], "")
        self.assertEqual(rows[-2]["macro_change_points"], "")
        self.assertEqual(rows[-1]["macro_change_points"], "-1")

    def test_full_window_differences_include_real_preceding_month_when_available(self):
        dates = m.month_window(date(2026, 11, 30), 61)
        rows = m.build_rows([score(d.isoformat(), i) for i, d in enumerate(dates)],
                            [], dates[-1], window_months=60)
        self.assertEqual(m.coverage(rows), (60, 60))
        self.assertTrue(all(r["macro_change_points"] == "1" for r in rows))
        without_baseline = m.build_rows([score(d.isoformat(), i) for i, d in enumerate(dates[1:])],
                                       [], dates[-1], window_months=60)
        self.assertEqual(m.coverage(without_baseline), (60, 59))

    def test_approved_events_retained_and_conflict_rejected(self):
        original = {"forecasts": []}
        prior = event("2026-09-20", 8100)
        new = event("2026-10-20", 8700, "2027-12-31")
        out = m.collect_events({}, original, {"banks": {"jpm": new}}, [prior], {})
        self.assertEqual(out, [prior, new])
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            m.collect_events({}, original, {"banks": {"jpm": dict(prior, points="8200")}}, [prior], {})

    def test_panel_displays_dates_and_not_a_fabricated_slope(self):
        from scripts.build_daily_v703_site import _month_end_markup
        table = m.build_rows([score("2026-09-29", 60), score("2026-10-30", 62)],
                             [event("2026-09-20", 8100)], date(2026, 10, 31))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            m.write_csv(root / m.MONTHLY_CSV, table)
            page = _month_end_markup(root)
            self.assertIn("2026-10-31", page)
            self.assertIn("2026-09-20", page)
            self.assertIn("沿用，無新版", page)
            self.assertIn("已核實 2／2 個月底分數，共 1 筆逐月微分", page)
            self.assertIn("本月體質分減前一個月體質分", page)
            self.assertIn("不算月度隱含報酬", page)
            self.assertEqual(page.count('class="v70-zoom-chart"'), 2)
