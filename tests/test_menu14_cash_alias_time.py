"""Exercise confirmed cash aliases through the read-only SQLite report pipeline."""
import unittest

from test_menu14_drift_cash import PREVIOUS, cash, inputs, planning
from test_menu14_position_cutoff import synthetic_snapshot


HOUSEHOLDS = ('AR', 'JO', 'MOU', 'LI')
OLD_UTC = '2026-10-15T11:55:00+00:00'
OLD_Z = '2026-10-15T11:55:00Z'
OLD_TAIPEI = '2026-10-15T19:55:00+08:00'


def cash_report(account, evidence_time, *, ledger_time=OLD_UTC, confirmed=True):
    snapshot = synthetic_snapshot(
        [('a', 'VT', PREVIOUS, 100000)], account=account,
        goals={'VT': 60, 'CASH_TWD': 40},
        balances=[cash('TWD', 10000000), cash('TWD', 10000000, ledger_time, 'b')],
    )
    evidence = [dict(
        owner_confirmed=confirmed, currency='TWD', account_key='a',
        source_reference='Synthetic owner-confirmed duplicate balance',
        earlier_aliases=[dict(account_key='b', as_of_utc=evidence_time)],
    )]
    return inputs(snapshot, account=account, aliases=evidence)


class Menu14CashAliasTimeTests(unittest.TestCase):
    def assert_plan(self, account, ledger_time, evidence_time, confirmed, *, duplicate):
        _, context, report = cash_report(account, evidence_time, ledger_time=ledger_time,
                                         confirmed=confirmed)
        plan = planning(report)
        expected = ('100000.00', '200000.00', '120000.00') if duplicate else (
                    '200000.00', '300000.00', '180000.00')
        vt_amount = next(row[2] for row in plan['budget_rows'] if row[0] == 'VT')
        self.assertEqual((plan['cash_twd'], plan['total_twd'], vt_amount), expected)
        self.assertEqual(context['market']['excluded_report_cash_aliases'],
                         [['b', 'TWD']] if duplicate else [])

    def test_same_instant_across_timestamp_spellings(self):
        for account in HOUSEHOLDS:
            for ledger_time, evidence_time in (
                (OLD_UTC, OLD_TAIPEI), (OLD_Z, OLD_UTC), (OLD_TAIPEI, OLD_Z),
                (OLD_UTC, OLD_UTC),
            ):
                with self.subTest(account=account, ledger=ledger_time, evidence=evidence_time):
                    self.assert_plan(account, ledger_time, evidence_time, True, duplicate=True)

    def test_distinct_unconfirmed_or_unverifiable_times_keep_both(self):
        for account in HOUSEHOLDS:
            for evidence_time, confirmed in (
                ('2026-10-15T19:55:01+08:00', True), (OLD_UTC, False),
                ('2026-10-15T11:55:00', True), ('unreadable', True), (None, True),
            ):
                with self.subTest(account=account, evidence=evidence_time, confirmed=confirmed):
                    self.assert_plan(account, OLD_UTC, evidence_time, confirmed, duplicate=False)
