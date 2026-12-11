import copy
import datetime as dt
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import build_daily_v703_site as builder
from scripts import refresh_v703_predeploy as predeploy
from scripts import v703_hlw_carry as hlw


NOW = dt.datetime.fromisoformat("2026-11-29T11:30:00+00:00")


class HlwCarryTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(Path("data/8_macro_supplement_verified.json").read_text())
        self.row = self.data["items"]["m06_rstar"]
        # Keep this regression reproducible after the live supplement advances.
        self.row.update(value=hlw.VALUE, unit="%", observation_date=hlw.OBSERVATION,
                        source_url=hlw.SOURCE, publication_date="2026-08-28",
                        vintage="2026Q2 real-time US HLW", status="OK",
                        method="NY Fed official workbook " + hlw.WORKBOOK_SHA256)
        self.row.pop("carryForward", None)
        self.row.pop("last_verified_at", None)
        verified = {"status": "FOUND", "url": hlw.SOURCE, "value": hlw.VALUE,
                    "observation_date": hlw.OBSERVATION, "unit": "%",
                    "checked_at": "2026-11-19T10:20:27+08:00", "notes": hlw.WORKBOOK_SHA256}
        self.row["candidate_checks"][0].update(verified)

    def test_preserves_verified_value_source_and_date_until_release(self):
        carried = hlw.mark_hlw_carry(self.row, NOW)
        self.assertEqual(carried["status"], "USABLE")
        for key in ("value", "observation_date", "source_url", "publication_date", "candidate_checks"):
            self.assertEqual(carried[key], self.row[key])
        self.assertEqual(builder._validate("m06_rstar", carried, NOW.date(), {}, NOW), [])
        expiry = dt.datetime.fromisoformat(hlw.NEXT_RELEASE)
        self.assertTrue(hlw.valid_hlw_carry(carried, expiry - dt.timedelta(seconds=1)))
        self.assertFalse(hlw.valid_hlw_carry(carried, expiry))
        self.assertTrue(builder._validate("m06_rstar", carried, expiry.date(), {}, expiry))
        self.assertTrue(builder._validate("m06_output_gap", carried, NOW.date(), {}, NOW))

    def test_rejects_changed_value_or_evidence(self):
        carried = hlw.mark_hlw_carry(self.row, NOW)
        for key, value in (("value", 0), ("observation_date", "2026-09-30"),
                           ("source_url", "https://example.com"), ("method", "unknown")):
            with self.subTest(key=key):
                self.assertFalse(hlw.valid_hlw_carry({**carried, key: value}, NOW))
        bad = copy.deepcopy(carried)
        bad["carryForward"]["nextReleaseAtUtc"] = "2027-01-01T00:00:00Z"
        self.assertFalse(hlw.valid_hlw_carry(bad, NOW))

    def test_stale_official_workbook_at_release_time_stops_refresh(self):
        cutoff = dt.datetime.fromisoformat(hlw.NEXT_RELEASE)
        old = dict(observation_date=hlw.OBSERVATION, value=hlw.VALUE)
        with patch("scripts.update_hlw_rstar.download_official", return_value=b"x"), \
             patch("scripts.update_hlw_rstar.get_real_time_us_rstar", return_value=old):
            predeploy.refresh_hlw_for_publication(self.data, cutoff - dt.timedelta(seconds=1))
            with self.assertRaisesRegex(ValueError, "V703_HLW_RELEASE_PENDING"):
                predeploy.refresh_hlw_for_publication(self.data, cutoff)
        self.assertEqual(self.row["observation_date"], hlw.OBSERVATION)
        self.assertEqual(self.row["value"], hlw.VALUE)

    def test_new_official_quarter_replaces_carried_value(self):
        self.data["items"]["m06_rstar"] = hlw.mark_hlw_carry(self.row, NOW)
        new = dict(observation_date="2026-09-30", value=0.95, url=hlw.SOURCE,
                   sheet="2026Q3", cell="K269", sha256="a"*64)
        with patch("scripts.update_hlw_rstar.download_official", return_value=b"x"), \
             patch("scripts.update_hlw_rstar.get_real_time_us_rstar", return_value=new):
            predeploy.refresh_hlw_for_publication(self.data, dt.datetime.fromisoformat(hlw.NEXT_RELEASE))
        updated = self.data["items"]["m06_rstar"]
        self.assertEqual((updated["observation_date"], updated["value"], updated["status"]),
                         ("2026-09-30", 0.95, "OK"))
        self.assertNotIn("carryForward", updated)
        self.assertEqual(updated["candidate_checks"][0]["observation_date"], "2026-09-30")


if __name__ == "__main__":
    unittest.main()
