from datetime import date, datetime, timezone
import json
import unittest
from scripts.monthly_research.review_v70_quarterly_macro_inputs import compatibility, inspect_day, review_monthly_anchor

def row():
    return {"observation_date": "2027-01-04", "score_status": "FORMAL_VALID",
            "feed_asof_utc": "2027-01-04T22:10:00Z", "run_timestamp_utc": "2027-01-04T22:11:00Z",
            "daily_record_id": "test-id", "feed_sha256": "test-hash",
            "raw_indicator_values_json": '{"m07":22,"m01":1}',
            "indicator_provenance_json": json.dumps({
                "m07": {"dataDate": "2027-01-04", "value": 22, "status": "OK", "source": "https://example.com"},
                "m01": {"dataDate": "2027-01-05", "value": 1, "status": "OK", "source": "https://example.com"}})}

class ArchiveReviewTests(unittest.TestCase):
    def test_preserves_provenance_and_never_publishes(self):
        got = inspect_day([row()], date(2027, 1, 4))
        self.assertEqual(got["candidate_indicator_dates"], {"m07": "2027-01-04"})
        self.assertIn("m01", got["unavailable"])
        self.assertFalse(got["publication_allowed"])
        self.assertNotIn("health_score", got)

    def test_late_and_prior_market_vintages_rejected(self):
        a = {**row(), "run_timestamp_utc": "2027-01-05T17:00:00Z"}
        b = row()
        b["indicator_provenance_json"] = b["indicator_provenance_json"].replace("2027-01-04", "2027-01-03")
        got = inspect_day([a, b], date(2027, 1, 4))
        self.assertEqual(got["status"], "NO_VERIFIED_SAME_SESSION_ARCHIVE")

    def test_monthly_cutoff_matches_previous_ny_close_and_taipei_archive_label(self):
        class Calendar:
            def is_session(self, day): return True
            def session_close(self, day):
                return datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)
            def date_to_session(self, day, direction):
                if direction != "previous" or day != "2026-11-30":
                    raise ValueError(day)
                return datetime(2026, 11, 30)
        good = {**row(), "observation_date": "2026-12-01",
                "feed_asof_utc": "2026-11-30T23:29:40Z", "run_timestamp_utc": "2026-11-30T23:31:40Z",
                "daily_record_id": "correct-market-day"}
        good["indicator_provenance_json"] = good["indicator_provenance_json"].replace("2027-01-04", "2026-11-30")
        late = {**good, "feed_asof_utc": "2026-12-01T18:00:00Z", "run_timestamp_utc": "2026-12-01T18:01:00Z",
                "daily_record_id": "too-late"}
        result = review_monthly_anchor([good, late], datetime(2026, 12, 4, 8, tzinfo=timezone.utc), Calendar())
        self.assertEqual(result["daily_record_id"], "correct-market-day")
        self.assertEqual(result["archive_row_label"], "2026-12-01")
        self.assertEqual(result["cutoff_taipei"], "2026-12-01T16:00:00+08:00")
        self.assertEqual(result["candidate_indicator_dates"]["m07"], "2026-11-30")
        self.assertFalse(result["publication_allowed"])

    def test_formal_status_required(self):
        got = inspect_day([{**row(), "score_status": "DEMONSTRATION"}], date(2027, 1, 4))
        self.assertNotIn("daily_record_id", got)

    def test_original_nyse_breadth_is_not_assumed_from_a_generic_label(self):
        dated = {"s05": "2026-11-30"}
        proxy = compatibility(dated, {"s05": {
            "source": "https://www.eoddata.com/stockquote/INDEX/MMFI.htm"}})
        self.assertIn("original_NYA50R", proxy["not_certified_for_research_score"]["s05"])
        original = compatibility(dated, {"s05": {
            "source": "https://stockcharts.com/h-sc/ui?s=%24NYA50R"}})
        self.assertIn("s05", original["same_source_series_candidates"])
