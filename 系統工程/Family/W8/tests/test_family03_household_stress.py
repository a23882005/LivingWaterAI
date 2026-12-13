"""Numerical and time-alignment contract for Menu 03 historical stress."""
from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import family03_household_stress as replay
import family03_prices as prices
import family03_target as target


DAYS = ["2022-09-01", "2022-09-02", "2022-09-06", "2022-09-07"]
CAL = {"US": (DAYS[0], DAYS[-1], set(DAYS)), "TWSE": (DAYS[0], DAYS[-1], set(DAYS)),
       "FX_TW": (DAYS[0], DAYS[-1], set(DAYS))}
CASE = {"id": "test", "calendar": "US", "start": DAYS[0], "end": DAYS[-1], "early_closes": {}}


def part(ticker, kind, units, currency="TWD", cal="US"):
    return dict(ticker=ticker, listing=ticker, kind=kind, units=units, currency=currency, calendar=cal,
                verified=True, venue=cal)


def data(stock=(100, 97, 75, 90), rates=None, basis="price"):
    v = {"assets": {"A1|US|TWD": dict(calendar="US", basis=basis, rows=dict(zip(DAYS, stock)), source="fixture"),
                    "A1|US|USD": dict(calendar="US", basis=basis, rows=dict(zip(DAYS, stock)), source="fixture")},
         "fx": {}}
    if rates is not None:
        v["fx"]["USD"] = dict(calendar="FX_TW", basis="fx", rows=dict(zip(DAYS, rates)), source="fixture")
    return v


def run(parts, market=None, cal=None, case=CASE):
    return replay.replay({"id": "x", "name": "x", "positions": parts},
                         DAYS, case, cal or CAL, market or data(), {})


class StressContract(unittest.TestCase):
    def test_values_and_drawdown(self):
        for units, pnl, d in ((800_000, 920_000, -20), (600_000, 940_000, -15)):
            out = run([part("A1", "STOCK", units), part("CASH", "CASH", 1_000_000-units)])
            self.assertEqual((out["期末金額"], out["最大回撤百分比"]), (pnl, d))
            self.assertEqual(sum(p["期末損益貢獻"] for p in out["部位"]), pnl - 1_000_000)
            self.assertEqual(out["低點日期"], DAYS[2])

    def test_rising_peaks(self):
        out = run([part("A1", "STOCK", 1_000_000)], data(stock=(100, 110, 88, 95)))
        self.assertEqual((out["期末報酬百分比"], out["最大回撤百分比"]), (-5, -20))
        self.assertEqual((out["高點日期"], out["低點日期"]), (DAYS[1], DAYS[2]))

    def test_dollar_security_and_cash(self):
        ps = [part("A1", "STOCK", 600_000, "USD"), part("USD", "CASH", 200_000, "USD"),
              part("TWD", "CASH", 200_000)]
        out = run(ps, data(stock=(100, 100, 100, 100), rates=(30, 30, 33, 33), basis="total_return"))
        self.assertEqual(out["期末金額"], 1_080_000)
        self.assertEqual([p["期末損益貢獻"] for p in out["部位"]], [60_000, 20_000, 0])
        self.assertEqual(out["報酬口徑"], "含息與分割調整")
        price = run(ps, data(stock=(100, 100, 100, 100), rates=(30, 30, 33, 33)))
        self.assertEqual(price["報酬口徑"], "價格報酬（未含息）")
        self.assertNotIn("比較差距", out)

    def test_gaps_and_closed_session(self):
        ps = [part("A1", "STOCK", 600_000, "USD"), part("TWD", "CASH", 400_000)]
        mid = data(rates=(30, None, 32, 33))
        self.assertEqual(run(ps, mid)["狀態"], "只有期末可算")
        hid = data(stock=(100, None, 75, 90), rates=(30, 31, 32, 33))
        self.assertNotIn("最大回撤百分比", run(ps, hid))
        fx_closed = {**CAL, "FX_TW": (DAYS[0], DAYS[-1], {DAYS[0], DAYS[2], DAYS[3]})}
        self.assertEqual(run(ps, mid, fx_closed)["狀態"], "完整可比較")
        self.assertNotIn("期末金額", run(ps, data(rates=(30, 31, 32, None))))
        self.assertEqual(run([part("TWD", "CASH", 1_000_000)], hid)["期末金額"], 1_000_000)
        late = [{**ps[0], "listed_from": "2026-01-01"}, ps[1]]
        self.assertIn("當時尚未上市", [x["原因"] for x in run(late, mid)["缺項"]])

    def test_no_look_ahead_and_early_close(self):
        ps = [part("A1", "STOCK", 1_000_000, "USD")]
        case = {**CASE, "early_closes": {"US": {DAYS[1]: "13:00"}}}
        m = data(stock=(100, [90, DAYS[1] + "T15:00:00-04:00"], 80, 90), rates=(30, 31, 32, 33))
        self.assertEqual(run(ps, m, case=case)["狀態"], "只有期末可算")
        self.assertEqual(replay.close_at("US", DAYS[1], case).isoformat(), DAYS[1] + "T13:00:00-04:00")
        self.assertEqual(replay.close_at("US", "2020-03-06", CASE).strftime("%z"), "-0500")
        self.assertEqual(replay.close_at("US", "2020-03-09", CASE).strftime("%z"), "-0400")

    def test_whole_account_weights_and_unknown(self):
        retained = [part("USD", "CASH", 200_000, "USD")]
        g = target.stress_group("本人", "plan1", {"VT": 60, "NVDA": 40}, "draft", retained,
                                lambda ticker, units: part(ticker, "STOCK", units, "USD"))
        self.assertEqual({p["ticker"]: p["units"] for p in g["positions"]},
                         {"USD": 200_000, "VT": 480_000, "NVDA": 320_000})
        original = replay.replay({"id": "original", "name": "x", "status": "無原配置"}, DAYS, CASE, CAL, data(), {})
        self.assertEqual(original["狀態"], "無原配置")
        self.assertEqual(target.stress_group("本人", "p", {"VT": 100}, "v", None, None)["status"], "缺資料")

    def test_actual_vanguard_three_cases(self):
        all_cases = replay.cases()["cases"]
        histories = replay.public_history()["cases"]
        for case in all_cases:
            with self.subTest(case=case["id"]):
                h = histories[case["id"]]
                cal = dict(prices._comparison_calendars())
                cal.update({m: (r["from"], r["through"], set(r["sessions"])) for m, r in h["calendars"].items()})
                days = replay.days_for(case, cal)
                p = {"id":"VOO", "name":"VOO", "positions":[part("VOO","STOCK",800_000,"USD"),
                                                                 part("TWD","CASH",200_000)]}
                out = replay.replay(p, days, case, cal, h, {})
                self.assertEqual(out["狀態"], "完整可比較", out.get("缺項"))
                # Independent fixed-shares valuation from the published daily points.
                stock = h["assets"]["VOO|US|USD"]["rows"]
                forex = h["fx"]["USD"]["rows"]
                end_values = []
                for day in days:
                    fx = forex[max(k for k in forex if k <= day)]
                    end_values.append(200_000 + 800_000 * stock[day] / stock[days[0]] * fx / forex[days[0]])
                worst = min(v / max(end_values[:i+1]) - 1 for i, v in enumerate(end_values))
                self.assertEqual(out["期末金額"], round(end_values[-1], 2))
                self.assertAlmostEqual(out["最大回撤百分比"], worst * 100, places=5)
                self.assertEqual(len(out["每日整戶估值"]), len(days))
                self.assertAlmostEqual(Decimal(str(out["部位"][0]["期末損益貢獻"])),
                                       Decimal(str(out["期末損益金額"])), places=2)


if __name__ == "__main__":
    unittest.main()
