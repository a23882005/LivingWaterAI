"""Replay disappeared working orders through the actual menu 04 entry point."""

import argparse
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import verify_menu04_order_receipt_entry as fixture


def read_json(descriptor):
    return json.loads(Path(descriptor['local_path']).read_text())


def broker_receipt(folder, owner, snapshot, *, quantity='5', position_as_of=fixture.BEFORE_FILL,
                   trade=None, omit_position=False, positions_complete=False,
                   orders=None, order_retrieval=None, position_retrieval=None):
    position_data = {'account': owner['account'], 'currency': owner['currency'],
                     'positions_complete': positions_complete}
    if position_as_of is not None:
        position_data['position_as_of'] = position_as_of
    receipt = fixture.broker_receipt(
        folder, owner, snapshot, order_retrieval or fixture.TODAY, orders or [], quantity=quantity,
        position_retrieval=position_retrieval or fixture.AFTER_FILL,
        position_data=position_data, trades=[trade] if trade else None, another_symbol=True)
    manifest = read_json(receipt)
    if omit_position:
        original_positions = read_json(manifest['positions'])
        data = original_positions['value']['structuredContent']
        data['positions'] = [row for row in data['positions'] if row['contract_id'] != 1002]
        manifest['positions'].update(fixture.descriptor(folder, 'get_account_positions.json', original_positions))
    return fixture.descriptor(folder, 'broker.json', manifest)


def time_window_cases(execution, baseline):
    def at(day, hour, minute):
        return datetime(2026, 12, day, hour, minute, tzinfo=fixture.TW).isoformat()

    def fill(day, hour, minute, position_as_of, quantity='5'):
        return {'position_as_of': position_as_of, 'quantity': quantity,
                'trade': {**execution, 'trade_time': at(day, hour, minute)}}

    old_position = at(7, 0, 5)
    stale_gap = Decimal(500) if baseline else None
    return [
        ('cross-midnight-execution', fill(6, 23, 58, at(6, 23, 55)), Decimal(5), stale_gap),
        ('execution-after-working-orders-query', fill(7, 0, 17, old_position), Decimal(5), stale_gap),
        ('empty-with-no-execution', {'position_as_of': old_position}, Decimal(5), Decimal(500)),
        ('same-day-execution-before-working-orders-query', fill(7, 0, 12, old_position), Decimal(5), None),
        ('confirmed-post-fill-zero', fill(7, 0, 17, at(7, 0, 19), '0'), Decimal(0), Decimal(1000)),
        ('execution-after-its-own-receipt', fill(7, 0, 21, old_position), Decimal(5), Decimal(500)),
        ('execution-at-position-cutoff', fill(7, 0, 17, at(7, 0, 17), '0'), Decimal(0), Decimal(1000)),
    ]


def working_order_cases(execution, baseline):
    def at(minute):
        return datetime(2026, 12, 7, 0, minute, tzinfo=fixture.TW).isoformat()

    execution = {**execution, 'side': 'BUY', 'size': '3', 'trade_time': at(17)}
    working = {'order_id': 1, 'symbol': 'VT', 'contract_id': 1002,
               'account': execution['account'], 'currency': 'USD', 'side': 'BUY',
               'order_status': 'SUBMITTED', 'total_shares_qty': 3, 'cum_shares_qty': 0,
               'remaining_shares_qty': 3, 'order_time': at(12)}
    trade_after_orders = {'position_as_of': at(18), 'position_retrieval': at(18),
                          'orders': [working], 'trade': execution}
    checked_orders = {'position_as_of': at(18), 'position_retrieval': at(18),
                      'order_retrieval': at(19), 'trade': execution}
    completed = {**working, 'order_status': 'FILLED', 'cum_shares_qty': 3, 'remaining_shares_qty': 0}
    return [
        ('same-buy-filled-after-working-orders-query', trade_after_orders,
         Decimal(5), Decimal(200) if baseline else None),
        ('genuinely-working-buy', {'quantity': '2', 'position_as_of': at(14),
                                  'position_retrieval': at(14), 'orders': [working]},
         Decimal(2), Decimal(500)),
        ('post-fill-positions-and-empty-working-list', checked_orders, Decimal(5), Decimal(500)),
        ('post-fill-positions-and-zero-remaining',
         {**checked_orders, 'orders': [completed]}, Decimal(5), Decimal(500)),
        ('foreign-account-execution-does-not-match',
         {**trade_after_orders, 'trade': {**execution, 'account': 'OTHER'}}, Decimal(5), Decimal(200)),
        ('foreign-currency-execution-does-not-match',
         {**trade_after_orders, 'trade': {**execution, 'currency': 'TWD'}}, Decimal(5), Decimal(200)),
        ('another-contract-execution-does-not-match',
         {**trade_after_orders, 'trade': {**execution, 'contract_id': 1003}}, Decimal(5), Decimal(200)),
        ('another-order-execution-does-not-invalidate-this-order',
         {**trade_after_orders, 'trade': {**execution, 'order_id': 7}}, Decimal(5), Decimal(200)),
        ('execution-after-own-receipt-cannot-invalidate-order',
         {**trade_after_orders, 'trade': {**execution, 'trade_time': at(21)}}, Decimal(5), Decimal(200)),
    ]


def run_cases(root, folder, account, baseline, windows=None, working_fills=None):
    from family_input import TABLES, read_snapshot
    from menu04_release import RELEASE_VERSION, select04

    client = 'fam_' + sha256(account.encode()).hexdigest()[:32]
    owner = dict(client_id=client, account='SYNTHETIC-' + account,
                 broker='IBKR', currency='USD', funding_domain='INVESTMENT')
    source_db = fixture.make_database(folder, client, fixture.ALIASES[account], owner, TABLES, another_symbol=True)
    if working_fills:
        with sqlite3.connect(source_db) as db:
            db.execute("UPDATE portfolio_position SET quantity_decimal = '2' WHERE instrument_key = 'VT'")
    snapshot = read_snapshot(source_db, expected_client_id=client)
    initial = source_db.read_bytes()
    execution = {'trade_id': 'SYNTHETIC-FULL-FILL', 'order_id': 1, 'symbol': 'VT', 'contract_id': 1002,
                 'side': 'SELL', 'size': '5', 'currency': 'USD', 'account': owner['account'],
                 'trade_time': fixture.TRADE_TIME}
    full_fill = {'trade': execution}
    post_fill = {**full_fill, 'quantity': '0', 'position_as_of': fixture.TODAY}
    cases = [
        ('empty-and-no-execution', {}, Decimal(5), Decimal(500)),
        ('verified-full-sale-with-pre-fill-position', full_fill, Decimal(5), Decimal(500) if baseline else None),
        ('verified-full-sale-with-explicit-zero', post_fill, Decimal(0), Decimal(1000)),
    ]
    if windows:
        cases = time_window_cases(execution, windows == 'baseline')
    elif working_fills:
        cases = working_order_cases(execution, working_fills == 'baseline')
    elif not baseline:
        cases += [
            ('omitted-position-does-not-infer-a-zero-holding',
             {**post_fill, 'omit_position': True, 'positions_complete': True}, None, None),
            ('empty-with-execution-from-another-account',
             {'trade': {**execution, 'account': 'OTHER'}}, Decimal(5), Decimal(500)),
            ('empty-with-execution-in-another-currency',
             {'trade': {**execution, 'currency': 'TWD'}}, Decimal(5), Decimal(500)),
            ('verified-full-sale-with-post-fill-retrieval-only',
             {**full_fill, 'position_as_of': None}, Decimal(5), None),
            ('trade-without-execution-time-cannot-use-retrieval-time',
             {**full_fill, 'trade': {name: value for name, value in execution.items() if name != 'trade_time'}
              | {'retrieved_at': fixture.TODAY}}, Decimal(5), None),
        ]
    for label, sources, expected_quantity, expected_gap in cases:
        workdir = folder / label
        workdir.mkdir()
        work = fixture.SyntheticWork(account, client, source_db)
        receipt = broker_receipt(workdir, owner, snapshot, **sources)
        native = fixture.native_configuration(root, workdir, snapshot, owner, receipt, another_symbol=True)
        if expected_quantity is None:
            # The separate omission probe focuses a symbol present in the broker reply.
            native['focus_symbol'] = 'SPY'
        with patch('current_analysis_delivery.current_judgment', return_value=deepcopy(fixture.FIXED_JUDGMENT)):
            result = select04(work, work_dir=workdir / 'run', fetch_drive=work.fetch,
                              menu04={'native_source_config': native})

        assert result['menu04_release_version'] == RELEASE_VERSION
        report = result['result']
        assert report['trade_action'] == 'NO_TRADE' and report['trade_authorization'] == 'NONE'
        assert report['canonical_result'] is None
        assert work.reads == [work.files.ledger_id] and source_db.read_bytes() == initial
        assert Decimal(report['cash_trial']['decimal_values']['available']) == 800
        rows = {row['symbol']: row for row in report['analysis_result']['positions']}
        assert 'SPY' in rows, (label, sorted(rows))
        assert Decimal(rows['SPY']['holding']['quantity']) == 5
        unaffected = rows['SPY']['current_analysis']['recommendation']['order_adjusted_reference_gap']
        assert Decimal(unaffected['positive_gap_amount']) == 500
        vt = rows.get('VT')
        if expected_quantity is None:
            if vt is not None:
                assert vt['holding']['quantity'] is None
                assert vt['current_analysis']['recommendation']['order_adjusted_reference_gap'] is None
            print(f'{account} {RELEASE_VERSION} {label}: VT quantity not inferred, '
                  'SPY gap USD 500, cash USD 800, no writes or trades')
            continue
        assert set(rows) == {'VT', 'SPY'}, (label, sorted(rows))
        assert Decimal(vt['holding']['quantity']) == expected_quantity, label
        recommendation = vt['current_analysis']['recommendation']
        adjusted = recommendation['order_adjusted_reference_gap']
        assert recommendation['buy_gap_amount'] is None
        reference = Decimal(adjusted['positive_gap_amount']) if adjusted else None
        assert reference == expected_gap, (label, reference, expected_gap, recommendation['order_source'])
        if reference is None:
            assert 'active_orders_and_fill_reconciliation' in recommendation['missing_fields']
            component = recommendation['confirmed_holdings_component']
            assert Decimal(component['positive_gap_amount']) == 1000 - expected_quantity * 100
            rendered = report['recommendation_report']
            reason = '成交是否已反映在持倉仍待核對'
            assert all(reason in rendered[fmt] for fmt in ('markdown', 'html'))
        print(f'{account} {RELEASE_VERSION} {label}: VT {expected_quantity} shares, '
              f'order-adjusted gap {reference if reference is not None else "PENDING"}, '
              'SPY gap USD 500, cash USD 800, no writes or trades')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', nargs='?', type=Path, default=Path(__file__).resolve().parents[1])
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--baseline', action='store_true', help='Reproduce the bug in the .8 release.')
    modes.add_argument('--time-windows', choices=('fixed', 'baseline'),
                       help='Check fills across midnight and after the working orders query.')
    modes.add_argument('--working-fills', choices=('fixed', 'baseline'),
                       help='Check fills that still appear as open in an earlier order response.')
    parser.add_argument('--account', choices=fixture.ALIASES, default='AR')
    args = parser.parse_args()
    if args.time_windows or args.working_fills:
        evaluated = datetime(2026, 12, 7, 0, 25, tzinfo=fixture.TW)
        times = dict(EVALUATED=evaluated, TODAY=(evaluated - timedelta(minutes=10)).isoformat(),
                     AFTER_FILL=(evaluated - timedelta(minutes=5)).isoformat(),
                     APPROVED=(evaluated - timedelta(minutes=40)).isoformat(),
                     OLDER=(evaluated - timedelta(hours=2)).isoformat(),
                     YESTERDAY=(evaluated - timedelta(days=1)).isoformat())
        with patch.multiple(fixture, **times):
            run(args)
    else:
        run(args)


def run(args):
    with TemporaryDirectory() as temporary:
        workspace = Path(temporary)
        root = workspace / 'distribution'
        shutil.copytree(args.runtime.resolve() / '系統工程', root / '系統工程',
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(args.runtime.resolve() / 'menu04_release.py', root / 'menu04_release.py')
        history = root / 'data/market_history/global'
        history.mkdir(parents=True)
        dates = [(fixture.EVALUATED.date() - timedelta(days=i)).isoformat() for i in range(21, 0, -1)]
        series = 'Date,Open,High,Low,Close,Volume\n' + ''.join(f'{day},100,101,99,100,100000\n' for day in dates)
        items = {}
        for symbol in ('VT', 'SPY'):
            fixture.descriptor(history, f'{symbol}.csv', series)
            items[symbol] = dict(status='OK', rows=len(dates), latest_observation=dates[-1],
                                 last_verified_utc=fixture.TODAY)
        fixture.descriptor(history, 'manifest.json', {'items': items})
        sys.path[:0] = [str(root), str(root / '系統工程/Family/W5'), str(root / '系統工程/Family/W8')]
        run_cases(root, workspace, args.account, args.baseline, args.time_windows, args.working_fills)


if __name__ == '__main__':
    main()
