"""Verify the first execution after an omitted zero position through select04."""
import argparse
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import verify_menu04_disappeared_fill_entry as existing

fixture = existing.fixture


def run_cases(root, folder, account, baseline, windows=None, working_fills=None):
    from family_input import TABLES, read_snapshot
    from menu04_release import RELEASE_VERSION, select04

    client = 'fam_' + sha256(account.encode()).hexdigest()[:32]
    owner = dict(client_id=client, account='SYNTHETIC-' + account,
                 broker='IBKR', currency='USD', funding_domain='INVESTMENT')
    db = fixture.make_database(folder, client, fixture.ALIASES[account], owner, TABLES,
                               another_symbol=True)
    original = db.read_bytes()
    snapshot = read_snapshot(db, expected_client_id=client)
    trade = dict(symbol='VT', contract_id=1002, trade_id='SYNTHETIC-FILL', order_id=15,
                 account=owner['account'], currency='USD', side='BUY', size='3',
                 trade_time=fixture.TRADE_TIME)
    omitted = {'omit_position': True, 'positions_complete': True}
    cases = [
        ('omitted-with-first-execution', {**omitted, 'trade': trade}, 0, 1000 if baseline else None),
        ('explicit-zero-with-execution', {'quantity': '0', 'trade': trade}, 0, None),
        ('reconciled-three-shares', {'quantity': '3', 'trade': trade,
                                    'position_as_of': fixture.AFTER_FILL,
                                    'position_retrieval': fixture.AFTER_FILL}, 3, 700),
        ('omitted-without-execution', omitted, 0, 1000),
        ('omitted-with-other-account-execution',
         {**omitted, 'trade': {**trade, 'account': 'OTHER-SYNTHETIC-ACCOUNT'}}, 0, 1000),
        ('omitted-with-other-currency-execution',
         {**omitted, 'trade': {**trade, 'currency': 'TWD'}}, 0, 1000),
        ('omitted-with-other-contract-execution',
         {**omitted, 'trade': {**trade, 'contract_id': 1003}}, 0, 1000),
    ]
    for label, sources, quantity, gap in cases:
        case = folder / label
        case.mkdir()
        work = fixture.SyntheticWork(account, client, db)
        receipt = existing.broker_receipt(case, owner, snapshot, **{
            'position_as_of': fixture.BEFORE_FILL,
            'position_retrieval': fixture.BEFORE_FILL, **sources})
        config = fixture.native_configuration(root, case, snapshot, owner, receipt,
                                              another_symbol=True)
        config['focus_symbol'] = 'VT'
        with patch('current_analysis_delivery.current_judgment',
                   return_value=deepcopy(fixture.FIXED_JUDGMENT)):
            response = select04(work, work_dir=case / 'run', fetch_drive=work.fetch,
                                menu04={'native_source_config': config})

        assert response['menu04_release_version'] == RELEASE_VERSION
        assert work.reads == [work.files.ledger_id] and db.read_bytes() == original
        report = response['result']
        assert report['trade_action'] == 'NO_TRADE' and report['trade_authorization'] == 'NONE'
        assert report['canonical_result'] is None
        rows = {row['symbol']: row for row in report['analysis_result']['positions']}
        assert set(rows) == {'VT', 'SPY'}
        assert Decimal(rows['VT']['holding']['quantity']) == quantity, label
        recommendation = rows['VT']['current_analysis']['recommendation']
        reference = recommendation['order_adjusted_reference_gap']
        assert (Decimal(reference['positive_gap_amount']) if reference else None) == gap, label
        if gap is None:
            assert recommendation['order_source']['unreconciled_fill_symbols'] == ['VT'], label
            assert 'active_orders_and_fill_reconciliation' in recommendation['missing_fields'], label
            assert all('成交是否已反映在持倉仍待核對' in report['recommendation_report'][fmt]
                       for fmt in ('markdown', 'html')), label
        spy = rows['SPY']['current_analysis']['recommendation']['order_adjusted_reference_gap']
        assert Decimal(spy['positive_gap_amount']) == 500
        assert Decimal(report['cash_trial']['decimal_values']['available']) == 800
        print(account, RELEASE_VERSION, label, f'VT shares={quantity} gap={gap}',
              'SPY gap=500 cash=800 READ_ONLY NO_TRADE')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', nargs='?', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--account', required=True, choices=fixture.ALIASES)
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    with patch.object(existing, 'run_cases', run_cases):
        existing.run(argparse.Namespace(runtime=args.runtime, account=args.account,
                                        baseline=args.baseline, time_windows=None, working_fills=None))


if __name__ == '__main__':
    main()
