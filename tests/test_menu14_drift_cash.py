"""Regression of the shared Menu 14 report with synthetic, read-only inputs."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '系統工程' / 'Family' / 'W8'))

from formal_report_source import build_report_source, cash_at
from menu14_current_analysis import _digest, build_current_report_inputs
from w6_current_data import build_w6_current_data
from w6_member_render import _comparison_blocks

CLIENT = 'fam_' + '1' * 32
CUTOFF = '2026-10-15T12:00:00+00:00'
PREVIOUS = '2026-10-15T11:59:00+00:00'
FUTURE = '2026-10-15T20:00:01+08:00'
EXACT_LOCAL = '2026-10-15T20:00:00+08:00'


def cash(currency, minor, time=PREVIOUS, account='a'):
    return dict(account_key=account, currency_code=currency, reported_cash_minor=minor,
                as_of_utc=time, version=1, data_state='VERIFIED', source_reference='Synthetic ledger cash')


def snapshot(positions, goals, balances=(), digits=None):
    all_keys = set(positions) | set(goals)
    instruments = [dict(instrument_key=key, ticker=('SGOV' if key.startswith('SGOV') else key),
                        exchange_code='TEST', identity_state='KNOWN', quote_currency='TWD',
                        instrument_label=key) if not key.startswith('CASH_')
                   else dict(instrument_key=key, ticker=None, identity_state='KNOWN', instrument_label=key)
                   for key in sorted(all_keys)]
    tables = dict(
        portfolio_account=[dict(client_id=CLIENT, account_key=key) for key in ('a', 'b')],
        portfolio_instrument=instruments,
        portfolio_position=[dict(account_key='a', instrument_key=key, as_of_utc=PREVIOUS,
                                 quantity_decimal=str(units), position_source_reference='Synthetic position')
                            for key, units in positions.items()],
        currency_registry=[dict(currency_code=code, minor_digits=scale, data_state='VERIFIED')
                           for code, scale in (digits if digits is not None else dict(TWD=2, USD=2, JPY=0)).items()],
        cash_balance_snapshot=list(balances),
        final_target_version=[dict(target_key='MAIN', version_no=1, lifecycle_state='CONFIRMED',
                                   confirmed_at_utc=PREVIOUS, completeness_state='COMPLETE',
                                   confirmation_source_ref='Synthetic target confirmation')],
        final_target_allocation=[dict(target_key='MAIN', version_no=1, instrument_key=key,
                                      allocation_state='ACCEPTED', weight_units=weight*10000)
                                 for key, weight in goals.items()])
    return dict(schema_version='Family.W5.W1Snapshot.v1', tables=tables, client_id=CLIENT,
                identity=dict(client_id=CLIENT, family_alias='mou'),
                data_provenance='SOURCE_BACKED', trade_authorization='NONE',
                source_sha256='1'*64, payload_digest=_digest(tables))


def inputs(snap, *, pool=None, unpriced=(), aliases=None, rates=None, account='MOU',
           position_classes=None, evaluation_at=CUTOFF, quote_at=PREVIOUS):
    formal = build_report_source(snap, account=account, expected_client_id=CLIENT,
                                 position_cutoff=evaluation_at, position_classes=position_classes)
    quotes = [dict(ticker=item, market='TEST', currency='TWD', price='1',
                   observed_at=quote_at, source_reference='Synthetic market quote', verified=True)
              for item in sorted({r['ticker'] for r in snap['tables']['portfolio_instrument']
                                  if r['ticker'] and r['ticker'] not in unpriced})]
    if rates is None:
        rates = {code: dict(rate=rate, as_of=PREVIOUS, source_reference='Synthetic exchange quote', verified=True)
                 for code, rate in dict(JPY='0.21', USD='30').items()}
    observations = dict(client_id=CLIENT, source_db_sha256=snap['source_sha256'], evaluation_at=evaluation_at,
                        quotes=quotes, fx_to_twd=rates, confirmed_report_pool=pool,
                        confirmed_report_cash_scopes=aliases)
    output = build_current_report_inputs(snap, observations, expected_client_id=CLIENT, account=account,
                                         source=formal)
    composition = build_w6_current_data(formal, output['market'], output['engine'])
    return formal, output, composition


def approval(*currencies):
    return dict(owner_confirmed=True, target_key='MAIN', target_version=1,
                confirmed_at=PREVIOUS, source_reference='Synthetic owner confirmation of target scope',
                account_keys=['a'], cash_accounts=[dict(account_key='a', currency=code) for code in currencies])


def by_symbol(report):
    return {row['標的']: row for row in report['drift']}


def planning(report):
    return report['menu14_report_details']['planning']


class Menu14DriftCashTests(unittest.TestCase):
    def test_same_pool_cash_changes_drift_and_keeps_securities_pie(self):
        snap = snapshot({'VT': 100}, {'VT': 60, 'CASH_TWD': 40}, [cash('TWD', 10000)])
        _, _, report = inputs(snap, pool=approval('TWD'))
        self.assertEqual(report['current_total_twd'], '100')
        self.assertEqual(report['actual'][0]['權重'], '1')
        vt, twd = (by_symbol(report)[code] for code in ('VT', 'TWD_CASH'))
        self.assertEqual((vt['實際權重'], vt['實際比例分母TWD'], vt['差異百分點']), ('0.5', '200.00', '-10.00'))
        self.assertEqual(twd['差異百分點'], '10.00')
        html = ''.join(_comparison_blocks(report))
        self.assertIn('少配 10.00 個百分點', html)
        self.assertIn('多配 10.00 個百分點', html)

    def test_unconfirmed_or_outside_cash_never_generates_deltas(self):
        for pool in (None, approval()):
            with self.subTest(pool=pool):
                _, _, report = inputs(snapshot({'VT': 100}, {'VT': 60, 'CASH_TWD': 40},
                                               [cash('TWD', 10000)]), pool=pool)
                vt = by_symbol(report)['VT']
                self.assertEqual((vt['實際權重'], vt['目標權重'], vt['差異百分點']), ('1', '0.6', ''))
                html = ''.join(_comparison_blocks(report))
                self.assertIn('不可直接比較', html)
                self.assertNotIn('多配', html)
                self.assertNotIn('少配', html)

    def test_unpriced_holding_keeps_the_comparison_pending(self):
        _, _, report = inputs(snapshot({'VT': 100, 'UNPRICED': 8}, {'VT': 100}),
                              unpriced={'UNPRICED'}, pool=approval())
        self.assertEqual(report['current_total_twd'], '100')
        self.assertFalse(report['drift_scope']['comparable'])
        self.assertEqual(by_symbol(report)['UNPRICED']['比較狀態'], '待估值')
        self.assertIn('UNPRICED（未估值）', report['drift_scope']['excluded'])
        self.assertTrue(all(row['差異百分點'] == '' for row in report['drift']))

    def test_same_coverage_with_no_cash_can_compare(self):
        _, _, report = inputs(snapshot({'VT': 50, 'EXAMPLE': 50}, {'VT': 60, 'EXAMPLE': 40}), pool=approval())
        self.assertTrue(report['drift_scope']['comparable'])
        self.assertEqual(by_symbol(report)['VT']['差異百分點'], '-10.00')

    def test_sgov_roles_each_compare_when_both_are_known(self):
        goals = {'SGOV_BOND': 30, 'SGOV_DRY': 20, 'VT': 50}
        _, _, report = inputs(snapshot(goals, goals))
        rows = by_symbol(report)
        self.assertEqual(set(rows), set(goals))
        self.assertTrue(all(row['差異百分點'] == '0.00' for row in rows.values()))
        self.assertEqual(''.join(_comparison_blocks(report)).count('持平（0.00 個百分點）'), 3)

    def test_combined_and_partially_assigned_sgov_use_one_total(self):
        for holdings in ({'SGOV': 50, 'VT': 50}, {'SGOV_BOND': 30, 'SGOV': 20, 'VT': 50}):
            with self.subTest(holdings=holdings):
                _, _, report = inputs(snapshot(holdings, {'SGOV_BOND': 30, 'SGOV_DRY': 20, 'VT': 50}))
                rows = by_symbol(report)
                self.assertEqual(rows['SGOV']['列型'], '合計')
                self.assertEqual(rows['SGOV']['實際金額TWD'], '50')
                self.assertEqual(rows['SGOV']['差異百分點'], '0.00')
                self.assertEqual(rows['SGOV_DRY']['比較狀態'], '未分配')
                self.assertEqual(rows['SGOV_DRY']['實際權重'], '')
                self.assertEqual(rows['SGOV_BOND']['差異百分點'], '')
                primary = (row for row in report['drift'] if row['列型'] != '角色明細')
                self.assertEqual(sum(Decimal(row['實際金額TWD']) for row in primary), Decimal(100))

    def test_select_latest_within_cutoff_before_discarding_future_row(self):
        for balances, expected in (
            ([cash('TWD', 2000000), cash('TWD', 3000000, FUTURE)], '120000.00'),
            ([cash('TWD', 2000000), cash('TWD', 2500000, EXACT_LOCAL), cash('TWD', 3000000, FUTURE)],
             '125000.00'),
        ):
            with self.subTest(expected=expected):
                snap = snapshot({'VT': 100000}, {'VT': 100}, balances)
                formal, _, report = inputs(snap)
                self.assertEqual(planning(report)['total_twd'], expected)
                rows, missing = cash_at(formal, datetime.fromisoformat('2026-10-15T12:00:01+00:00'))
                self.assertFalse(missing)
                self.assertEqual(rows[0]['reported_cash_minor'], 3000000)
                self.assertEqual(rows[0]['as_of_utc'], FUTURE)

    def test_no_timely_balance_is_flagged_without_substituting_other_account(self):
        _, _, report = inputs(snapshot({'VT': 100}, {'VT': 60, 'CASH_TWD': 40},
                                       [cash('TWD', 10000, FUTURE), cash('TWD', 30000, account='b')]),
                              pool=approval('TWD'))
        self.assertFalse(report['drift_scope']['comparable'])
        self.assertIn('TWD 本輪有效餘額待核', planning(report)['cash_issues'])
        self.assertEqual(by_symbol(report)['TWD_CASH']['實際金額TWD'], '')
        self.assertEqual(by_symbol(report)['VT']['實際比例分母TWD'], '100')

    def test_existing_confirmed_lilian_cash_alias_logic_remains_single(self):
        old_stamp = '2026-10-15T11:55:00+00:00'
        balances = [cash('TWD', 10000000), cash('TWD', 10000000, old_stamp, 'b')]
        aliases = [dict(owner_confirmed=True, currency='TWD', account_key='a',
                        source_reference='Synthetic duplicate evidence',
                        earlier_aliases=[dict(account_key='b', as_of_utc=old_stamp)])]
        _, _, report = inputs(snapshot({'VT': 100000}, {'VT': 60, 'CASH_TWD': 40}, balances),
                              pool=approval('TWD'), aliases=aliases)
        self.assertEqual(planning(report)['cash_twd'], '100000.00')
        self.assertEqual(by_symbol(report)['TWD_CASH']['實際金額TWD'], '100000.00')

    def test_jpy_twd_and_usd_use_registered_ledger_minor_digits(self):
        for balances, scopes, expected in (
            ([cash('JPY', 100000)], ('JPY',), '121000.00'),
            ([cash('JPY', 100000), cash('TWD', 1000000), cash('USD', 1000)],
             ('JPY', 'TWD', 'USD'), '131300.00'),
        ):
            with self.subTest(scopes=scopes):
                snap = snapshot({'VT': 100000}, {'VT': 60, 'CASH_JPY': 40}, balances)
                formal, output, report = inputs(snap, pool=approval(*scopes))
                plan = planning(report)
                self.assertEqual(plan['total_twd'], expected)
                self.assertEqual({r[0]: r[1] for r in plan['cash_rows']}['JPY'], '100000')
                self.assertEqual(sum(Decimal(r[2]) for r in plan['budget_rows']), Decimal(expected))
                self.assertEqual(sum(Decimal(r[4]) for r in plan['cash_rows']) + Decimal('100000'),
                                 Decimal(expected))
                full = build_w6_current_data(
                    formal,
                    dict(output['market'], included_cash_accounts=[
                        dict(account_key='a', currency=unit, included=True) for unit in scopes]),
                    dict(output['engine'], status='OK'))
                self.assertEqual(Decimal(full['current_total_twd']), Decimal(expected))
                self.assertEqual(Decimal(by_symbol(full)['JPY_CASH']['實際金額TWD']), Decimal('21000'))

    def test_missing_currency_metadata_or_rate_is_reported_in_both_paths(self):
        for digits, rates, reason in (
            ({'TWD': 2}, None, 'JPY 缺正式幣別小數位'),
            (None, {}, 'JPY 缺截點內可核匯率'),
        ):
            with self.subTest(reason=reason):
                snap = snapshot({'VT': 100000}, {'VT': 60, 'CASH_JPY': 40},
                                [cash('JPY', 100000)], digits=digits)
                formal, output, report = inputs(snap, pool=approval('JPY'), rates=rates)
                self.assertIn(reason, planning(report)['cash_issues'])
                self.assertFalse(report['drift_scope']['comparable'])
                full = build_w6_current_data(
                    formal, dict(output['market'], included_cash_accounts=[
                        dict(account_key='a', currency='JPY', included=True)]),
                    dict(output['engine'], status='OK'))
                self.assertIn(reason, full['cash_issues'])
                self.assertFalse(full['drift_scope']['comparable'])


if __name__ == '__main__':
    unittest.main()
