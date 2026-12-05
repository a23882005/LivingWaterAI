"""Regression tests for the Arthur-only approved-W1 analysis path."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest


W8 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(W8))
from menu14_current_analysis import CONTRACT, _digest, build_arthur_current_report_inputs

CLIENT = 'fam_' + 'a' * 32


def inputs():
    def instrument(key, ticker, market, currency):
        return dict(instrument_key=key, ticker=ticker, exchange_code=market,
                    quote_currency=currency, identity_state='KNOWN')

    historical = '2026-10-26T07:00:00Z'
    tables = {
        'portfolio_account': [{'account_key': 'ledger'}],
        'portfolio_instrument': [instrument('s', '2454', 'TWSE', 'TWD'),
                                 instrument('v', 'VT', 'NYSE_ARCA', 'USD'),
                                 instrument('b', 'SGOV', 'NYSE_ARCA', 'USD')],
        'portfolio_position': [dict(account_key='ledger', instrument_key='s', as_of_utc=historical,
                                    quantity_decimal='4', position_source_reference='fixture ledger',
                                    cost_state='KNOWN', cost_currency='TWD', cost_basis_total_decimal='420',
                                    cost_source_reference='fixture owner cost')],
        'final_target_version': [dict(target_key='LONG_TERM', version_no=2, lifecycle_state='CONFIRMED',
                                      completeness_state='COMPLETE', confirmed_at_utc=historical,
                                      confirmation_source_ref='fixture approved target')],
        'final_target_allocation': [dict(target_key='LONG_TERM', version_no=2, instrument_key=key,
                                         weight_units=units, allocation_state='ACCEPTED')
                                    for key, units in [('s', 200_000), ('v', 600_000), ('b', 200_000)]],
        'cash_balance_snapshot': [dict(account_key='ledger', currency_code='TWD', as_of_utc=historical,
                                       version=1, cash_snapshot_id='fixture', reported_cash_minor=100_000,
                                       source_reference='fixture owner reported', data_state='NEEDS_REVIEW')],
    }
    snapshot = dict(schema_version='Family.W5.W1Snapshot.v1', client_id=CLIENT,
                    source_sha256='f' * 64, data_provenance='SOURCE_BACKED', trade_authorization='NONE',
                    identity=dict(client_id=CLIENT, family_alias='Arthur'),
                    tables=tables, payload_digest=_digest(tables))
    observations = dict(client_id=CLIENT, source_db_sha256=snapshot['source_sha256'],
                        evaluation_at='2026-12-06T00:00:00+08:00', quotes=[
                        dict(ticker='2454', market='TWSE', currency='TWD', price='100',
                             observed_at='2026-12-04T13:30:00+08:00',
                             source_reference='fixture exchange', verified=True)])
    return snapshot, observations


class ArthurCurrentAnalysisTests(unittest.TestCase):
    def test_prices_existing_shares_and_reuses_priors_without_w2(self):
        snapshot, observations = inputs()
        before = deepcopy(snapshot)
        report = build_arthur_current_report_inputs(snapshot, observations, expected_client_id=CLIENT)
        market, engine = report['market'], report['engine']
        self.assertEqual(CONTRACT, engine['analysis_contract'])
        self.assertEqual('PARTIAL', engine['status'])
        self.assertEqual(2, engine['analysis_results']['existing_approved_target_version'])
        self.assertEqual('400', engine['analysis_results']['priced_recorded_holdings_subtotal_twd'])
        self.assertEqual('-20', engine['analysis_results']['position_cost_reconciliation'][0]['pnl_twd'])
        self.assertEqual('80.0', engine['analysis_results']['recorded_holdings_weight_comparison']['2454']['gap_percentage_points'])
        self.assertEqual([], market['included_cash_accounts'])
        self.assertEqual('400', market['position_values_twd'][0]['market_value_twd'])
        self.assertEqual(before, snapshot)

    def test_quote_and_radar_can_be_absent_while_target_and_cash_remain(self):
        snapshot, observations = inputs()
        observations['quotes'] = []
        report = build_arthur_current_report_inputs(snapshot, observations, expected_client_id=CLIENT)
        market, engine = report['market'], report['engine']
        self.assertEqual('LONG_TERM', market['confirmed_target_key'])
        self.assertIsNone(engine['analysis_results']['priced_recorded_holdings_subtotal_twd'])
        self.assertEqual('NO_VERIFIED_QUOTE', market['market_as_of_kind'])
        self.assertIn('radar', engine['missing_sections'])
        self.assertEqual('OBSERVED', engine['approved_w6_section_content']['actions'][0]['data_state'])

    def test_source_backed_classes_use_the_approved_four_view_formula(self):
        snapshot, observations = inputs()
        observations['classifications'] = {
            ticker: dict(class_id=class_id, source_reference='fixture ' + ticker)
            for ticker, class_id in [('2454', 'S07'), ('VT', 'S01'), ('SGOV', 'B01')]
        }
        radar = build_arthur_current_report_inputs(snapshot, observations, expected_client_id=CLIENT)['engine']['approved_report_radar']
        self.assertEqual('W6-GRADE-v1.0', radar['method'])
        self.assertEqual(4, len(radar['views']))
        self.assertTrue(all(len(view['levels']) == 6 for view in radar['views'].values()))

    def test_rejects_a_different_client_different_snapshot_and_wrong_currency(self):
        snapshot, observations = inputs()
        for patch in [dict(client_id='fam_'+'0'*32), dict(source_db_sha256='0'*64)]:
            with self.subTest(patch=patch), self.assertRaises(PermissionError):
                build_arthur_current_report_inputs(snapshot, {**observations, **patch}, expected_client_id=CLIENT)
        observations['quotes'][0]['currency'] = 'USD'
        with self.assertRaisesRegex(PermissionError, 'AR14_QUOTE_SECURITY_OR_CURRENCY_MISMATCH'):
            build_arthur_current_report_inputs(snapshot, observations, expected_client_id=CLIENT)


if __name__ == '__main__':
    unittest.main()
