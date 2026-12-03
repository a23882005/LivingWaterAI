from datetime import date
import json
import unittest
from scripts.monthly_research.review_v70_quarterly_macro_inputs import inspect_day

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

    def test_formal_status_required(self):
        got = inspect_day([{**row(), "score_status": "DEMONSTRATION"}], date(2027, 1, 4))
        self.assertNotIn("daily_record_id", got)
