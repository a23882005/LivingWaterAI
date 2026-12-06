"""Verify the published Menu 04.8 broker evidence and cash output modules."""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


RELEASE = Path(__file__).resolve().parent
REPOSITORY = RELEASE.parents[2]
FAMILY = Path('系統工程/Family')


def verify_release_subset():
    manifest = json.loads((RELEASE / 'RELEASE.json').read_text())
    assert manifest['release_version'] == '93433e9-menu04.8'
    paths = sorted(path for path in RELEASE.rglob('*')
                   if path.is_file() and path.suffix in {'.py', '.json'}
                   and path.name not in {'RELEASE.json', Path(__file__).name})
    assert paths
    for path in paths:
        relative = path.relative_to(RELEASE).as_posix()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == manifest['files'][relative], relative
    print(f'{len(paths)} published subset files match the formal ZIP manifest')


def verify_fills():
    from broker_snapshot_source import read
    from verify_menu04_order_receipt_entry import (
        AFTER_FILL, BEFORE_FILL, EVALUATED, TODAY, TRADE_TIME, YESTERDAY, broker_receipt,
    )

    client = 'CI-SYNTHETIC'
    owner = {'client_id': client, 'account': 'CI-USD', 'currency': 'USD'}
    snapshot = {'source_sha256': 'a' * 64}
    request = {'client_id': client, 'run_id': 'CI-SYNTHETIC-01', 'owner': owner,
               'client_snapshot': {'payload': snapshot}, 'evaluation_at': EVALUATED.isoformat()}
    order = {'order_id': 1, 'symbol': 'VT', 'contract_id': 1002, 'account': owner['account'],
             'side': 'SELL', 'total_shares_qty': 5, 'cum_shares_qty': 0, 'remaining_shares_qty': 5,
             'order_status': 'SUBMITTED', 'order_time': YESTERDAY}
    partial = dict(order, order_status='PARTIALLY_FILLED', cum_shares_qty=2, remaining_shares_qty=3)
    trade = {'trade_id': 'CI-EXECUTION-01', 'order_id': 1, 'symbol': 'VT', 'side': 'SELL',
             'currency': 'USD', 'size': '2', 'trade_time': TRADE_TIME}
    post = {'quantity': '3', 'position_retrieval': AFTER_FILL,
            'position_data': {'position_as_of': TODAY}, 'trades': [trade]}
    same_state = {'broker_snapshot_id': 'CI-AFTER-FILL'}
    confirmation_required = 'BROKER_POSITION_FILL_RECONCILIATION_REQUIRED'
    cases = (
        ('no fills', TODAY, [order], {}, '5', None),
        ('orders rechecked empty', TODAY, [], {}, '5', None),
        ('stale order receipt', YESTERDAY, [order], {}, '5', 'BROKER_ORDER_RECEIPT_STALE'),
        ('position before partial fill', TODAY, [partial], {'position_retrieval': BEFORE_FILL}, '5',
         confirmation_required),
        ('position 3 without reconciliation proof', TODAY, [partial],
         {'quantity': '3', 'position_retrieval': AFTER_FILL}, '3', confirmation_required),
        ('post-fill position on same broker state', TODAY, [partial],
         {'quantity': '3', 'position_retrieval': AFTER_FILL, 'position_data': same_state,
          'order_data': same_state}, '3', None),
        ('post-fill position with original execution', TODAY, [partial], post, '3', None),
        ('execution after the broker position cutoff', TODAY, [partial],
         {**post, 'position_data': {'position_as_of': BEFORE_FILL}}, '3', confirmation_required),
        ('execution from another account', TODAY, [partial],
         {**post, 'trades': [{**trade, 'account': 'OTHER'}]}, '3', confirmation_required),
        ('execution with mismatched currency', TODAY, [partial],
         {**post, 'trades': [{**trade, 'currency': 'TWD'}]}, '3', confirmation_required),
    )
    with TemporaryDirectory() as directory:
        for index, (name, retrieved, orders, settings, holding, issue) in enumerate(cases):
            folder = Path(directory) / str(index)
            folder.mkdir()
            receipt = broker_receipt(folder, owner, snapshot, retrieved, orders, **settings)
            view = read(request, receipt)
            exposure = view['order_source']
            assert view['cash']['total'] == '800' and view['cash']['available'] is None
            assert view['positions'][0]['quantity'] == holding
            assert view['database_written'] is False and view['trade_action'] == 'NO_TRADE'
            if issue:
                assert not exposure['complete_for_open_order_exposure'] and issue in exposure['issues'], name
                if issue == confirmation_required:
                    assert exposure['unresolved_order_symbols'] == ['VT'], name
            else:
                assert exposure['complete_for_open_order_exposure'], name
                if orders == [partial]:
                    assert exposure['active_orders'][0]['remaining_qty'] == '3', name
            print(f'{name}: PASS')


def verify_cash_text():
    from recommendation_report import cash_availability_text

    approved = {'available': {'source_kind': 'MEMBER_CONFIRMED_NET_AVAILABLE'}}
    ledger = {'available': {'available_state': 'VERIFIED'}}
    settled = {'approved_account_cash_effective_at': '2026-12-06T19:20:00+08:00'}
    missing = [{'field_path': 'cash_state.available', 'assumed_value': '0'}]
    cases = (
        ('800', approved, settled, [], '本輪採本人核准 USD 800.00', '資料缺漏'),
        ('0', approved, settled, [], '本輪可用現金已確認為 0', '資料缺漏'),
        ('0', {}, {}, missing, '可用現金資料缺漏，本輪按 USD 0.00 試算', '已確認'),
        ('800', ledger, {}, [], '本戶帳本確認的可用現金 USD 800.00', '本人核准'),
    )
    for available, formal, settlement, assumptions, expected, unexpected in cases:
        trial = {'decimal_values': {'available': available}, 'currency': 'USD',
                 'formal_sources': formal, 'confirmed_net_settlement': settlement,
                 'assumptions': assumptions}
        actual = cash_availability_text(trial, {'available': None, 'total': '800'})
        assert expected in actual and unexpected not in actual, actual
        print(f'{expected}: PASS')


def main():
    verify_release_subset()
    for folder in ('W5', 'W8'):
        sys.path.insert(0, str(REPOSITORY / FAMILY / folder))
        sys.path.insert(0, str(RELEASE / FAMILY / folder))
    sys.path.insert(0, str(RELEASE / 'tests'))
    verify_fills()
    verify_cash_text()


if __name__ == '__main__':
    main()
