"""Offline regressions through the scheduled updater and both report renderers."""
import datetime as dt
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

from scripts import ib_market_history_update as updater
from scripts import send_action_gmail_report as mail


def bars(dates, prices):
    return pd.DataFrame({c: prices for c in updater.REQUIRED},
                        index=pd.DatetimeIndex(dates, name="Date"))


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cwd = os.getcwd()
        os.chdir(temp.name)
        self.addCleanup(os.chdir, cwd)
        Path("config").mkdir()

    def run_region(self, region, now, quotes, venues):
        Path(f"config/ib_{region}_symbols.txt").write_text("\n".join(venues))
        with patch.object(updater, "get_batch", side_effect=lambda batch, start:
                          (quotes.get(batch[0]), None if batch[0] in quotes else "source unavailable")), \
             patch.object(updater, "provider_session", side_effect=lambda symbol: (venues[symbol], updater.source_delay(venues[symbol]))), \
             patch.object(updater.time, "sleep"):
            updater.run(region, 1, dt.datetime.fromisoformat(now))
        root = updater.ROOT / region
        return root, json.loads((root / "manifest.json").read_text())["items"]

    def test_incident_and_post_auction(self):
        days = ["2026-12-09", "2026-12-10"]
        venues = {"VALU.L": "LSE", "VWRA.L": "LSE", "VT": "PCX"}
        quotes = {s: bars(days, v) for s, v in zip(venues, ([4.7045, 4.673], [181.86, 180.60], [100, 101]))}
        root, items = self.run_region("global", "2026-12-10T10:59:00+00:00", quotes, venues)
        for s in venues:
            self.assertEqual((items[s]["status"], items[s]["latest_observation"]), ("OK", days[0]))
            self.assertEqual(len(pd.read_csv(root / f"{s}.csv")), 1)
        summary = "\n".join(mail.history_lines(root, "全球"))
        self.assertIn("收盤日期 2026-12-09", summary)
        self.assertNotIn("180.60", summary)
        _, delayed = self.run_region("global", "2026-12-10T16:55:00+00:00", quotes, venues)
        self.assertEqual(delayed["VWRA.L"]["status"], "STALE")
        self.assertEqual(delayed["VWRA.L"]["latest_observation"], days[0])
        _, items = self.run_region("global", "2026-12-10T17:10:00+00:00", quotes, venues)
        self.assertEqual(items["VWRA.L"]["latest_observation"], days[1])
        self.assertEqual(items["VT"]["latest_observation"], days[0])

    def test_stale_taiwan_and_missing_exchange(self):
        root, items = self.run_region("taiwan", "2026-12-10T06:30:00+00:00",
                                      {"0050.TW": bars(["2026-12-09"], [99])}, {"0050.TW": "TAI"})
        self.assertEqual(items["0050.TW"]["status"], "STALE")
        self.assertIn("待更新（應有交易日 2026-12-10）", "\n".join(mail.history_lines(root, "台灣")))
        self.assertIn("資料日期 2026-12-09", "\n".join(mail.family_market_lines()))
        _, items = self.run_region("global", "2026-12-10T06:30:00+00:00",
                                   {"UNKNOWN": bars(["2026-12-09"], [99])}, {"UNKNOWN": "UNKNOWN"})
        self.assertNotEqual(items["UNKNOWN"]["status"], "OK")
        self.assertFalse((updater.ROOT / "global/UNKNOWN.csv").exists())

    def test_legacy_intraday_cache_does_not_mature_on_failure(self):
        root = updater.ROOT / "global"
        root.mkdir(parents=True)
        dest = root / "VALU.L.csv"
        bars(["2026-12-08", "2026-12-09", "2026-12-10"], [4.6, 4.7045, 4.673]).to_csv(dest)
        old = {"listing": updater.VALU_LISTING, "csv_sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
               "last_verified_utc": "2026-12-10T10:59:00+00:00"}
        (root / "manifest.json").write_text(json.dumps({"items": {"VALU.L": old}}))
        _, items = self.run_region("global", "2026-12-10T20:00:00+00:00", {}, {"VALU.L": "LSE"})
        self.assertEqual(items["VALU.L"]["status"], "STALE")
        self.assertEqual(mail.read_latest_close(root, "VALU.L", items["VALU.L"])[:2], ("2026-12-09", 4.7045))
        clean = dest.read_bytes()
        self.run_region("global", "2026-12-11T10:00:00+00:00", {}, {"VALU.L": "LSE"})
        self.assertEqual(clean, dest.read_bytes())
        self.assertEqual(mail.read_latest_close(root, "VALU.L", old), (None, None, None))

    def test_provider_identity_and_delay(self):
        fake = MagicMock()
        meta = {"symbol": "VALU.L", "exchangeName": "LSE", "exchangeTimezoneName": "Europe/London",
                "fullExchangeName": "London Stock Exchange", "currency": "USD"}
        fake.Ticker.return_value.get_history_metadata.return_value = meta
        with patch.dict(sys.modules, {"yfinance": fake}):
            self.assertEqual(updater.provider_session("VALU.L"), ("LSE", 20))
            for field, value in [("currency", "GBP"), ("symbol", "VALL.L"), ("exchangeName", "UNKNOWN"),
                                 ("exchangeTimezoneName", "America/New_York")]:
                with self.subTest(field=field), patch.dict(meta, {field: value}), self.assertRaises(ValueError):
                    updater.provider_session("VALU.L")

    def test_holiday_weekend_dst_and_early_close(self):
        for venue, instant, expected in [
            ("LSE", "2026-07-07T15:45Z", "2026-07-06"),
            ("LSE", "2026-12-24T12:49Z", "2026-12-23"),
            ("LSE", "2026-12-24T12:50Z", "2026-12-24"),
            ("NYQ", "2026-11-26T22:00Z", "2026-11-25"),
            ("NYQ", "2026-11-27T18:01Z", "2026-11-27"),
            ("NYQ", "2026-11-29T22:00Z", "2026-11-27"),
            ("TAI", "2026-12-25T08:00Z", "2026-12-24"),
        ]:
            with self.subTest(venue=venue, instant=instant):
                self.assertEqual(str(updater.completed_window(venue, instant)[1].date()), expected)
