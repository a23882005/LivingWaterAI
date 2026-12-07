"""Verify the .9 published subset and completed-fill broker receipt behavior."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


RELEASE = Path(__file__).resolve().parent
REPOSITORY = RELEASE.parents[2]
FAMILY = Path('系統工程/Family')


def verify_release_subset():
    manifest = json.loads((RELEASE / 'RELEASE.json').read_text())
    assert manifest['release_version'] == '93433e9-menu04.9'
    paths = sorted(path for path in RELEASE.rglob('*')
                   if path.is_file() and path.suffix in {'.py', '.json'}
                   and path.name not in {'RELEASE.json', Path(__file__).name})
    assert paths
    for path in paths:
        name = path.relative_to(RELEASE).as_posix()
        assert sha256(path.read_bytes()).hexdigest() == manifest['files'][name], name
    print(f'{len(paths)} published subset files match the formal ZIP manifest')


def verify_closed_fills():
    from broker_snapshot_source import read
    from verify_menu04_order_receipt_entry import (
        AFTER_FILL, BEFORE_FILL, EVALUATED, TODAY, TRADE_TIME, YESTERDAY, broker_receipt,
    )

    client = 'CI-SYNTHETIC'
    owner = {'client_id': client, 'account': 'CI-USD', 'currency': 'USD'}
    snapshot = {'source_sha256': 'a' * 64}
    request = {'client_id': client, 'run_id': 'CI-SYNTHETIC-09', 'owner': owner,
               'client_snapshot': {'payload': snapshot}, 'evaluation_at': EVALUATED.isoformat()}
    execution = {'trade_id': 'CI-EXECUTION-09', 'order_id': 1, 'contract_id': 1002,
                 'account': owner['account'], 'symbol': 'VT', 'side': 'SELL', 'currency': 'USD',
                 'size': '2', 'trade_time': TRADE_TIME}
    previous = {'position_retrieval': BEFORE_FILL,
                'position_data': {'position_as_of': BEFORE_FILL}, 'trades': [execution]}
    updated = {'position_retrieval': AFTER_FILL, 'quantity': '3',
               'position_data': {'position_as_of': TODAY}, 'trades': [execution]}
    order = {'order_id': 2, 'symbol': 'VT', 'contract_id': 1002, 'account': owner['account'],
             'side': 'SELL', 'total_shares_qty': 5, 'cum_shares_qty': 0, 'remaining_shares_qty': 5,
             'order_status': 'SUBMITTED', 'order_time': YESTERDAY}
    case_matrix = (
        ('working-empty-later-completed-fill', TODAY, [], previous, '5', ['VT']),
        ('working-empty-fill-reflected', TODAY, [], updated, '3', []),
        ('working-empty-no-trades-receipt', TODAY, [], {**previous, 'trades': None}, '5', []),
        ('working-empty-trade-from-other-account', TODAY, [],
         {**previous, 'trades': [{**execution, 'account': 'OTHER'}]}, '5', []),
        ('working-empty-trade-in-other-currency', TODAY, [],
         {**previous, 'trades': [{**execution, 'currency': 'TWD'}]}, '5', []),
        ('older-working-receipt-stays-unverified', YESTERDAY, [order],
         {**previous, 'trades': None}, '5', None),
        ('working-gtc-rechecked-today', TODAY, [order], {**previous, 'trades': None}, '5', []),
    )
    with TemporaryDirectory() as directory:
        for index, (name, received, orders, settings, holding, pending_symbols) in enumerate(case_matrix):
            folder = Path(directory) / str(index)
            folder.mkdir()
            receipt = broker_receipt(folder, owner, snapshot, received, orders,
                                     another_symbol=True, **settings)
            view = read(request, receipt)
            exposure = view['order_source']
            assert view['cash']['total'] == '800' and view['cash']['available'] is None, name
            assert {row['symbol']: row['quantity'] for row in view['positions']} == {'VT': holding, 'SPY': '5'}
            assert view['database_written'] is False and view['trade_action'] == 'NO_TRADE'
            assert exposure['complete_for_open_order_exposure'] == (pending_symbols == []), name
            assert exposure['unresolved_order_symbols'] == pending_symbols, name
            if received == YESTERDAY:
                assert 'BROKER_ORDER_RECEIPT_STALE' in exposure['issues'], name
            elif not orders:
                assert exposure['active_orders'] == [], name
            else:
                assert exposure['active_orders'][0]['remaining_qty'] == '5', name
            print(f'{name}: PASS')


def main():
    verify_release_subset()
    for folder in ('W5', 'W8'):
        sys.path.insert(0, str(REPOSITORY / FAMILY / folder))
        sys.path.insert(0, str(RELEASE / FAMILY / folder))
    sys.path.insert(0, str(RELEASE.parent / 'menu04.8' / 'tests'))
    verify_closed_fills()


if __name__ == '__main__':
    main()
