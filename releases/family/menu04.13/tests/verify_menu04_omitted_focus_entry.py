"""Replay the broker position omission from the official Menu 04 entry."""
import argparse
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import sys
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
    buy = dict(order_id=14, symbol='VT', contract_id=1002, account=owner['account'],
               side='BUY', total_shares_qty=3, cum_shares_qty=0, remaining_shares_qty=3,
               order_status='SUBMITTED', order_time=fixture.YESTERDAY)
    cases = [
        ('explicit-zero', {'quantity': '0'}, {}, 0, 1000),
        ('explicit-zero-working-buy', {'quantity': '0', 'orders': [buy]}, {}, 0, 700),
        ('complete-omitted', {'omit_position': True, 'positions_complete': True}, {}, 0, 1000),
        ('partial-omitted', {'omit_position': True}, {}, None, None),
        ('complete-omitted-working-buy', {'omit_position': True, 'positions_complete': True,
                                          'orders': [buy]}, {}, 0, 700),
        ('partial-omitted-working-buy', {'omit_position': True, 'orders': [buy]}, {}, None, None),
        ('paged-omitted', {'omit_position': True, 'positions_complete': True},
         {'next_page_token': 'SYNTHETIC-CONTINUATION'}, None, None),
        ('stale-state-omitted', {'omit_position': True, 'positions_complete': True,
                                'position_as_of': fixture.YESTERDAY}, {}, None, None),
        ('different-account-omitted', {'omit_position': True, 'positions_complete': True},
         {'account': 'OTHER-SYNTHETIC-ACCOUNT'}, None, None),
        ('wrong-currency-omitted', {'omit_position': True, 'positions_complete': True},
         {'currency': 'TWD'}, None, None),
        ('duplicate-contract', {}, {'duplicate_contract': True}, None, None),
    ]
    for label, data, overlay, expected_qty, expected_gap in cases:
        case = folder / label
        case.mkdir()
        work = fixture.SyntheticWork(account, client, db)
        receipt = existing.broker_receipt(case, owner, snapshot, **{
            'position_as_of': fixture.TODAY, **data})
        if overlay:
            manifest = existing.read_json(receipt)
            original_response = existing.read_json(manifest['positions'])
            position_data = original_response['value']['structuredContent']
            if label == 'duplicate-contract':
                position_data['positions'].append(deepcopy(position_data['positions'][0]))
            else:
                position_data.update(overlay)
            manifest['positions'].update(fixture.descriptor(
                case, 'get_account_positions.json', original_response))
            receipt = fixture.descriptor(case, 'broker.json', manifest)
        config = fixture.native_configuration(root, case, snapshot, owner, receipt,
                                              another_symbol=True)
        config['focus_symbol'] = 'VT'
        expected_error = None
        if label == 'duplicate-contract':
            expected_error = 'BROKER_POSITION_IDENTITY_OR_SCOPE_INVALID'
        elif baseline and data.get('omit_position'):
            expected_error = 'FOCUS_ASSET_SOURCE_MISSING_OR_AMBIGUOUS'
        try:
            with patch('current_analysis_delivery.current_judgment',
                       return_value=deepcopy(fixture.FIXED_JUDGMENT)):
                response = select04(work, work_dir=case / 'run', fetch_drive=work.fetch,
                                    menu04={'native_source_config': config})
        except ValueError as error:
            assert expected_error is not None and str(error) == expected_error, (label, error)
            print(account, RELEASE_VERSION, label, 'ABORT', str(error))
        else:
            assert expected_error is None, label
            assert response['menu04_release_version'] == RELEASE_VERSION
            report = response['result']
            assert report['trade_action'] == 'NO_TRADE' and report['trade_authorization'] == 'NONE'
            assert report['canonical_result'] is None
            rows = {row['symbol']: row for row in report['analysis_result']['positions']}
            assert set(rows) == {'SPY', 'VT'}
            vt = rows['VT']
            quantity = vt['holding']['quantity']
            assert (Decimal(quantity) if quantity is not None else None) == expected_qty
            recommendation = vt['current_analysis']['recommendation']
            reference = recommendation['order_adjusted_reference_gap']
            gap = reference and Decimal(reference['positive_gap_amount'])
            assert gap == expected_gap, (label, gap, expected_gap)
            if data.get('orders'):
                order = next(x for x in recommendation['order_source']['active_orders'] if x['asset_id']=='VT')
                assert Decimal(order['remaining_qty']) == 3
            if data.get('omit_position'):
                reason = ('本輪同帳完整持倉已核為零股' if expected_qty == 0 else '本輪持倉待核')
                assert all(reason in report['recommendation_report'][fmt] for fmt in ('markdown', 'html'))
            cash = Decimal(report['cash_trial']['decimal_values']['available'])
            spy = rows['SPY']['current_analysis']['recommendation']['order_adjusted_reference_gap']
            assert cash == 800 and Decimal(spy['positive_gap_amount']) == 500
            print(account, RELEASE_VERSION, label, 'qty='+str(quantity),
                  'gap='+str(gap), 'SPY=500 cash=800')
        assert work.reads == [work.files.ledger_id] and db.read_bytes() == original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('--account', choices=fixture.ALIASES, required=True)
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    with patch.object(existing, 'run_cases', run_cases):
        existing.run(argparse.Namespace(runtime=args.runtime, account=args.account,
                                        baseline=args.baseline, time_windows=None, working_fills=None))


if __name__ == '__main__':
    main()
