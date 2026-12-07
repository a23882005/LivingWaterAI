from datetime import datetime
import unittest

from test_menu14_drift_cash import CLIENT, CUTOFF, FUTURE, PREVIOUS, cash, inputs, planning
from test_menu14_position_cutoff import APPROVED_CLASSES, synthetic_snapshot
from menu14_current_analysis import build_current_report_inputs
from w6_report_workbook import SHEETS, _rows


ACCOUNTS = ('AR', 'JO', 'MOU', 'LI')
GOALS = {'VT': 60, 'CASH_TWD': 40}
EXPECTED = [('VT', '60000.00'), ('TWD_CASH', '40000.00')]


def owner_pool(account):
    return dict(owner_confirmed=True, target_key='MAIN' if account == 'MOU' else 'LONG_TERM',
                target_version=1, confirmed_at=PREVIOUS, account_keys=['a'],
                cash_accounts=[dict(account_key='a', currency='TWD')],
                source_reference='Synthetic owner-confirmed all-cash pool')


def cash_only_case(account, *, sold=False, missing_price=False, pending=False, confirmed=True):
    positions = [('a', 'VT', FUTURE if pending else PREVIOUS, 100000)] if sold or missing_price or pending else []
    snap = synthetic_snapshot(positions, account=account, goals=GOALS,
                              closure=CUTOFF if sold else None, balances=[cash('TWD', 10000000)])
    return inputs(snap, account=account, position_classes=APPROVED_CLASSES,
                  pool=owner_pool(account) if confirmed else None,
                  unpriced={'VT'} if missing_price else ())


def receipt_case(account, variant):
    snap = synthetic_snapshot([('a', 'VT', PREVIOUS, 100000)], account=account, goals=GOALS,
                              balances=[cash('TWD', 10000000)])
    formal, _, _ = inputs(snap, account=account, position_classes=APPROVED_CLASSES)
    observations = dict(client_id=CLIENT, source_db_sha256=snap['source_sha256'], evaluation_at=CUTOFF,
                        quotes=[dict(ticker='VT', market='TEST', currency='TWD', price='1',
                                     observed_at=PREVIOUS, source_reference='Synthetic quote', verified=True)],
                        round_reference='same-round')
    if variant != 'none':
        receipt = dict(verified=True, client_id='fam_' + '2'*32 if variant == 'foreign' else CLIENT,
                       source_db_sha256='2'*64 if variant == 'source' else snap['source_sha256'],
                       as_of=FUTURE if variant == 'future' else PREVIOUS,
                       round_reference='old-round' if variant == 'old' else 'same-round',
                       source_reference='Private receipt marker',
                       rows=[dict(symbol='VT', amount='17293', currency='TWD', schedule='Internal schedule marker')])
        observations['verified_menu04_execution'] = receipt
    result = build_current_report_inputs(snap, observations, expected_client_id=CLIENT, account=account, source=formal)
    return formal, result


class Menu14CashOnlyAndOptionalReceiptTests(unittest.TestCase):
    def test_initial_cash_and_liquidated_etf_for_each_account(self):
        for account in ACCOUNTS:
            for sold in (False, True):
                with self.subTest(account=account, sold=sold):
                    formal, result, report = cash_only_case(account, sold=sold, confirmed=not sold)
                    plan = planning(report)
                    self.assertEqual(plan['total_twd'], '100000.00')
                    self.assertTrue(plan['cash_only'])
                    self.assertEqual({symbol: amount for symbol, _, amount in plan["budget_rows"]}, dict(EXPECTED))
                    rows, _ = _rows(report, result['market'], formal)
                    overview = {r[0]: r[1] for r in rows[SHEETS[3]]}
                    self.assertEqual(overview['規劃參考合計'], '100000.00')
                    self.assertEqual([overview[f'規劃參考｜{key}'] for key, _ in EXPECTED],
                                     [amount for _, amount in EXPECTED])

    def test_not_zero_when_evidence_is_incomplete(self):
        for flags in ({'missing_price': True}, {'pending': True}, {'confirmed': False}):
            with self.subTest(flags=flags):
                _, _, report = cash_only_case('MOU', **flags)
                self.assertIsNone(planning(report)['total_twd'])
                if flags.get('missing_price') or flags.get('pending'):
                    self.assertEqual(planning(report)['unpriced_symbols'], ['VT'])

    def test_optional_receipt_only_uses_matching_round_and_cutoff(self):
        for account in ACCOUNTS:
            for case in ('none', 'valid', 'old', 'future', 'foreign', 'source'):
                with self.subTest(account=account, case=case):
                    if case in ('foreign', 'source'):
                        with self.assertRaisesRegex(PermissionError, '^MENU14_EXECUTION_RECEIPT_BINDING_MISMATCH$'):
                            receipt_case(account, case)
                        continue
                    _, result = receipt_case(account, case)
                    details = result['engine']['menu14_report_details']
                    self.assertEqual(details['planning']['total_twd'], '200000.00')
                    self.assertEqual(len(details['execution']), int(case == 'valid'))
                    if case == 'valid':
                        self.assertEqual(details['execution'][0]['amount'], '17293')
                    else:
                        self.assertNotIn('Private receipt marker', repr(result))
                        self.assertNotIn('Internal schedule marker', repr(result))


if __name__ == '__main__':
    unittest.main()
