"""Synthetic broker receipt and original Menu 04 order-adjusted gap path."""
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from verify_menu04_holdings_and_cash import (
    broker_auth, client, database, file, new, owner, position, request, root,
)
from broker_snapshot_source import read
from family_input import digest
from formal_mode_analysis import native, native_orders, order_source, reference_orders_covered
from decimal import Decimal

yesterday = '2026-12-06T19:30:00+08:00'
sale = dict(order_id=1, symbol='VT', contract_id=1002, account=owner['account'],
            side='SELL', total_shares_qty=5, cum_shares_qty=0, remaining_shares_qty=5,
            order_status='SUBMITTED', order_time=yesterday)


def evaluate(folder, retrieved_at, orders, *, completed=False, receipt_account=None,
             aligned_state=None, another_symbol=False):
    folder = Path(mkdtemp(dir=folder))
    db, snapshot = database(folder)
    before = db.read_bytes()
    req = request(snapshot, {})
    def receipt(method, data, **metadata):
        return dict(file(folder, method+'.json', dict(status='fulfilled',
            value=dict(structuredContent=data, isError=False), **metadata)), tool_name=method)
    shared_state = ({'broker_snapshot_id': aligned_state, 'account': owner['account']}
                    if aligned_state else {})
    positions = [position('VT')]
    if another_symbol:
        positions.append(position('QQQ'))
    source = file(folder, 'manifest.json', dict(
        schema_version='Family.W5.ReadonlyBrokerSnapshot.v1', client_id=client, owner=owner,
        source_db_sha256=snapshot['source_sha256'], captured_at=new,
        owner_authorization=broker_auth(folder),
        positions=receipt('get_account_positions', dict(positions=positions, **shared_state)),
        balances=receipt('get_account_balances', dict(balances=[
            dict(currency='USD',cash_balance='800',settled_cash='800')])),
        orders=dict(receipt('get_account_orders', dict(orders=orders, **shared_state),
                            retrieved_at=retrieved_at, **({'account':receipt_account} if receipt_account else {})),
                    arguments={'show_completed':completed},
                    **({'source_mode':'MIXED_HISTORY_OBSERVATIONS_ONLY'} if completed else {}))))
    req['broker_snapshot_source_digest'] = digest(source)
    view = read(req, source)
    result = order_source(req, broker_orders=view['order_source'])
    assert db.read_bytes() == before and view['positions'][0]['quantity'] == '5'
    if another_symbol:
        assert view['positions'][1]['symbol'] == 'QQQ' and view['positions'][1]['quantity'] == '5'
    if not reference_orders_covered(result, 'VT'):
        return None, result
    deployment, _, _ = native(root)
    gap = deployment.calculate_position_gap(
        project_target_position_amount=Decimal(1000), target_rate=Decimal(1),
        confirmed_position_qty=Decimal(5), canonical_valuation_price=Decimal(100),
        active_orders=native_orders(root, result, 'VT', reference_only=True))
    return gap.positive_deployment_gap, result


if __name__ == '__main__':
    import sys
    with TemporaryDirectory() as path:
        folder = Path(path)
        assert evaluate(folder, new, [])[0] == 500
        assert evaluate(folder, new, [sale])[0] == 1000
        gap, result = evaluate(folder, yesterday, [sale])
        if '--baseline-orders' in sys.argv:
            assert gap == 1000 and result['complete_for_open_order_exposure']
            print('.6 reproduced: stale sale counted in USD 1000 order-adjusted gap')
        else:
            assert gap is None and 'BROKER_ORDER_RECEIPT_STALE' in result['issues']
            assert evaluate(folder, None, [sale])[0] is None
            assert evaluate(folder, '2026-12-07T20:01:00+08:00', [sale])[0] is None
            assert evaluate(folder, new, [sale], receipt_account='OTHER')[0] is None
            assert evaluate(folder, new, [sale], completed=True)[0] is None
            assert evaluate(folder, new, [{**sale,'order_status':'CANCELLED'}])[0] == 500
            partial = {**sale, 'order_status': 'PARTIALLY_FILLED',
                       'cum_shares_qty': 2, 'remaining_shares_qty': 3}
            assert evaluate(folder, new, [partial], aligned_state='SYNTHETIC-STATE')[0] == 800
            gap, result = evaluate(folder, new, [partial], another_symbol=True)
            assert gap is None
            assert not reference_orders_covered(result, 'VT')
            assert reference_orders_covered(result, 'QQQ')
            assert result['unresolved_order_symbols'] == ['VT']
            print('Nine synthetic order receipt cases passed')
            print('Unreconciled VT only: QQQ and both original position rows retained')
