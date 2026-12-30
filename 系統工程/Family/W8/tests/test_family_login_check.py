from datetime import datetime, timedelta, timezone
import unittest

from family_login_check import LoginRecord, check_before_work


HOUSES = ("Arthur", "Joseph", "MOU", "Lilian")
KEY = "20261201224501"
END = datetime(2026, 12, 2, 22, 45, tzinfo=timezone(timedelta(hours=8)))
ACTIVE = LoginRecord(KEY, "202612012245", "202612022245", "登入")


class Fixture:
    def __init__(self, record=ACTIVE, key=KEY):
        self.markdown = record.render()
        self.key = key
        self.writes = []
        self.conflict = False

    def login_key(self, household):
        return self.key

    def read(self, household):
        return self.markdown, "r1"

    def compare_and_set(self, household, version, markdown):
        if self.conflict:
            return False
        self.writes.append((household, version, markdown))
        self.markdown = markdown
        return True

    def check(self, now, household="Arthur"):
        return check_before_work(household, verifier=self, store=self, now=now)


class LoginCheckTests(unittest.TestCase):
    def test_four_houses_allow_before_end_and_expire_at_end(self):
        for house in HOUSES:
            with self.subTest(house=house):
                fixture = Fixture()
                self.assertTrue(fixture.check(END - timedelta(seconds=1), house).allowed)
                self.assertFalse(fixture.writes)
                result = fixture.check(END, house)
                self.assertFalse(result.allowed)
                self.assertTrue(result.changed)
                expected = ACTIVE.render().replace("Status 登入", "Status 逾時")
                self.assertEqual(fixture.writes, [(house, "r1", expected)])
                self.assertEqual(fixture.check(END, house).status, "逾時")
                self.assertEqual(len(fixture.writes), 1)

    def test_old_or_missing_key_never_writes(self):
        for key in ("20261201224502", None):
            with self.subTest(key=key):
                fixture = Fixture(key=key)
                self.assertFalse(fixture.check(END).allowed)
                self.assertFalse(fixture.writes)

    def test_nonactive_statuses_preserve_the_record(self):
        for status in ("登出", "逾時", "未啟用"):
            with self.subTest(status=status):
                fixture = Fixture(LoginRecord(KEY, ACTIVE.start, ACTIVE.end, status))
                self.assertEqual(fixture.check(END).status, status)
                self.assertFalse(fixture.writes)
        self.assertEqual(LoginRecord.parse("Key \n起始時間 \n結束時間 \nStatus 未啟用\n").status, "未啟用")

    def test_newer_login_is_not_overwritten(self):
        fixture = Fixture()
        fixture.conflict = True
        result = fixture.check(END)
        self.assertFalse(result.allowed)
        self.assertFalse(result.changed)
        self.assertEqual(fixture.markdown, ACTIVE.render())

    def test_bad_format_and_time_are_rejected(self):
        for text in (
            ACTIVE.render() + "額外欄位\n",
            ACTIVE.render().replace("Status 登入", "Status ACTIVE"),
            ACTIVE.render().replace("202612022245", "202613022245"),
            ACTIVE.render().replace("202612022245", "202612012245"),
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    LoginRecord.parse(text)
        with self.assertRaises(ValueError):
            Fixture().check(END.replace(tzinfo=None))


if __name__ == "__main__":
    unittest.main()
