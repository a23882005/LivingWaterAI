from datetime import date
from math import isnan
import unittest

from scripts.monthly_research.v70_spy_forward_close import forward_closes


class ForwardCloseCalendarTests(unittest.TestCase):
    def setUp(self):
        self.quarter = [{"三個月目標日": "2027-01-01", "後三個月取價交易日": ""}]

    def test_new_year_holiday_and_session_day_pending(self):
        for day in (1, 2, 3, 4):
            with self.subTest(day=day):
                self.assertTrue(isnan(forward_closes(self.quarter, {}, date(2027, 1, day))[0]))

    def test_exact_regular_session_close(self):
        prices = {date(2026, 12, 31): 600, date(2027, 1, 4): 610, date(2027, 1, 5): 620}
        self.assertEqual(forward_closes(self.quarter, prices, date(2027, 1, 6)), [610])

    def test_missing_due_session_cannot_use_later_available_quote(self):
        with self.assertRaisesRegex(ValueError, "required trading session 2027-01-04"):
            forward_closes(self.quarter, {date(2027, 1, 5): 620}, date(2027, 1, 6))

    def test_legacy_quote_date_cannot_override_calendar(self):
        self.quarter[0]["後三個月取價交易日"] = "2027-01-05"
        with self.assertRaisesRegex(ValueError, "calendar disagrees"):
            forward_closes(self.quarter, {}, date(2027, 1, 1))
