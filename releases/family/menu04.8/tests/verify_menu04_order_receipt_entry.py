"""Menu 04's broker receipt path through select04 with synthetic source inputs.

The confirmed stage rate is a fixture. Source binding, SQLite reads, the broker
reader, V82 gap arithmetic and the answer are the actual packaged code.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha1, sha256
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

TW = timezone(timedelta(hours=8))
EVALUATED = datetime(2026, 12, 6, 20, tzinfo=TW)
TODAY = (EVALUATED - timedelta(minutes=20)).isoformat()
BEFORE_FILL = (EVALUATED - timedelta(minutes=30)).isoformat()
TRADE_TIME = (EVALUATED - timedelta(minutes=25)).isoformat()
AFTER_FILL = (EVALUATED - timedelta(minutes=15)).isoformat()
APPROVED = (EVALUATED - timedelta(minutes=40)).isoformat()
OLDER = (EVALUATED - timedelta(hours=2)).isoformat()
YESTERDAY = (EVALUATED - timedelta(days=1)).isoformat()
FUTURE = (EVALUATED + timedelta(minutes=1)).isoformat()
ALIASES = {'AR': 'Arthur', 'JO': 'Joseph', 'MOU': 'mou', 'LI': 'Lilian'}
FIXED_JUDGMENT = {'mode': 'TREND', 'stage_reference': 'STAGE_9',
    'target_rate_reference': '1', 'target_amount_reference': '1000',
    'currency': 'USD', 'formal_deployment_decision': False,
    'execution_authorized': False, 'reason_codes': [], 'call_trace': []}


def descriptor(folder, name, payload):
    raw = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
    path = folder / name
    path.write_bytes(raw)
    return {'local_path': str(path), 'sha256': sha256(raw).hexdigest()}


def make_database(folder, client_id, alias, owner, tables, *, another_symbol=False):
    account = owner['account']
    domain = owner['funding_domain']
    entries = {
        'portfolio_account': dict(account_key=account, account_currency='USD',
                                  account_state='KNOWN', as_of_utc=OLDER),
        'portfolio_instrument': dict(instrument_key='VT', ticker='VT',
            quote_currency='USD', instrument_type='ETF', identity_state='KNOWN'),
        'portfolio_position': dict(account_key=account, instrument_key='VT',
                                  as_of_utc=OLDER, quantity_decimal='5', source_row='SYNTHETIC-ROW'),
        'account_broker_link': dict(account_key=account, broker_key='IBKR',
                                   link_state='ACTIVE', as_of_utc=OLDER),
        'account_ownership': dict(account_key=account, owner_client_id=client_id,
                                  ownership_state='VERIFIED', as_of_utc=OLDER),
        'funding_account_domain_link': dict(account_key=account, currency_code='USD',
            funding_domain_key=domain, link_state='VERIFIED', as_of_utc=OLDER),
        'funding_domain': dict(funding_domain_key=domain, domain_state='ACTIVE',
                               purpose_code='INVESTMENT_CANDIDATE', as_of_utc=OLDER),
        'cash_balance_snapshot': dict(account_key=account, currency_code='USD',
            cash_snapshot_id='TEST-APPROVED', as_of_utc=APPROVED, version=1,
            reported_cash_minor=80000, data_state='VERIFIED'),
        'currency_registry': dict(currency_code='USD', minor_digits=2),
    }
    path = folder / 'source.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE family_member_identity (client_id TEXT, family_alias TEXT)')
        db.execute('INSERT INTO family_member_identity VALUES (?, ?)', (client_id, alias))
        for table in tables:
            row = entries.get(table, {})
            cols = ['client_id TEXT', *(key + (' INTEGER' if type(val) is int else ' TEXT')
                                      for key, val in row.items())]
            db.execute(f'CREATE TABLE {table} ({",".join(cols)})')
            if row:
                insert = f'INSERT INTO {table} VALUES ({",".join("?" for _ in cols)})'
                db.execute(insert, (client_id, *row.values()))
                if another_symbol and table in ('portfolio_instrument', 'portfolio_position'):
                    db.execute(insert, (client_id, *('SPY' if val == 'VT' else val for val in row.values())))
        db.execute("CREATE VIEW cash_available_view AS SELECT *, 'VERIFIED' AS available_state, "
                   "reported_cash_minor AS available_minor FROM cash_balance_snapshot")
    return path


class SyntheticWork:
    number = 4

    def __init__(self, account, client_id, database):
        self.user_id = account
        self.client_id = client_id
        self.files = SimpleNamespace(ledger_id='SYNTHETIC-LEDGER-' + account)
        self.database = database
        self.reads = []

    def require_login(self):
        return self.user_id

    def _read_file(self, fetch_drive, file_id, destination):
        assert file_id == self.files.ledger_id
        self.reads.append(file_id)
        return fetch_drive(file_id, destination)

    def fetch(self, file_id, destination):
        assert file_id == self.files.ledger_id
        raw = self.database.read_bytes()
        destination.write_bytes(raw)
        return sha256(raw).hexdigest()


def broker_receipt(folder, owner, snapshot, retrieval, orders, *, account=None, currency=None,
                   show_completed=False, quantity='5', position_retrieval=None,
                   position_data=None, order_data=None, trades=None, another_symbol=False):
    def response(method, data, **metadata):
        proof = descriptor(folder, method + '.json', {
            'status': 'fulfilled',
            'value': {'structuredContent': data, 'isError': False},
            **metadata,
        })
        return dict(proof, tool_name=method)

    client = owner['client_id']
    auth = descriptor(folder, 'authorization.json', dict(
        schema_version='Family.W8.BrokerConnectionOwner.v1',
        client_id=client, owner=owner, trade_authorization='NONE', recorded_at=YESTERDAY,
        scope='READ_ONLY_RECONCILIATION_AND_ADVICE', source_reference='SYNTHETIC-AUTH'))
    position_metadata = {'retrieved_at': position_retrieval} if position_retrieval else {}
    position_rows = [dict(contract_id=1002, contract_description='VT', currency='USD',
                          asset_class='STK', position=quantity, market_price='100', average_price='100')]
    if another_symbol:
        position_rows.append({**position_rows[0], 'contract_id': 1003,
                              'contract_description': 'SPY', 'position': '5'})
    positions = response('get_account_positions', {**(position_data or {}), 'positions': position_rows},
                         **position_metadata)
    positions.update(position_metadata)
    balances = response('get_account_balances', {'balances': [
        dict(currency='USD', cash_balance='800', settled_cash='800')]})
    original_metadata = {}
    if retrieval is not None:
        original_metadata['retrieved_at'] = retrieval
    if account is not None:
        original_metadata['account'] = account
    if currency is not None:
        original_metadata['currency'] = currency
    original_orders = response('get_account_orders', {**(order_data or {}), 'orders': orders},
                               **original_metadata)
    original_orders['arguments'] = {'show_completed': show_completed}
    if show_completed:
        original_orders['source_mode'] = 'MIXED_HISTORY_OBSERVATIONS_ONLY'
    manifest = dict(
        schema_version='Family.W5.ReadonlyBrokerSnapshot.v1', client_id=client,
        owner=owner, source_db_sha256=snapshot['source_sha256'],
        captured_at=AFTER_FILL if position_retrieval else TODAY,
        owner_authorization=auth, positions=positions, balances=balances,
        orders=original_orders)
    if trades is not None:
        manifest['trades'] = response('get_account_trades', {'trades': trades},
            retrieved_at=manifest['captured_at'], arguments={'period': 'TODAY'}, account=owner['account'])
        manifest['trades'].update(retrieved_at=manifest['captured_at'], arguments={'period': 'TODAY'})
    return descriptor(folder, 'broker.json', manifest)


def native_configuration(root, folder, snapshot, owner, order_descriptor, *, another_symbol=False):
    from family_input import digest
    from market_bridge import read_macro_snapshot
    from native_asset_source import FORMAL_CLASSES

    client = owner['client_id']
    from approved_target_input import build_approved_target_view
    weights = {'VT': '0.5', 'SPY': '0.5'} if another_symbol else {'VT': '1'}
    lines = {symbol: f'| {symbol} | {Decimal(weight)*100:g}% | 1000 |'
             for symbol, weight in weights.items()}
    origin = descriptor(folder, 'target.md', '| 標的 | 比例 | 目標金額 USD 美元 |\n'
                        '| --- | --- | --- |\n' + '\n'.join(lines.values()) + '\n')
    approved = build_approved_target_view(client_id=client, source_path=origin['local_path'],
        source_reference='SYNTHETIC-TARGET', source_available_at=APPROVED,
        target_version=1, allocation_version='1',
        rows=[dict(source_line=line, weight=weights[symbol]) for symbol, line in lines.items()],
        mappings=[dict(instrument_id=symbol, ticker=symbol, asset_type='BROAD_ETF') for symbol in lines])
    target = approved['target']
    macro_source = descriptor(folder, 'macro.json', {
        'schema': 'V70.3/family-macro-feed-v3', 'asOf': OLDER,
        'verification': {'ready': True}, 'indicators': {'synthetic_test_source': {'status': 'MISSING'}}})
    macro_source['schema_version'] = 'Family.W5.VerifiedMacroFeedSource.v1'
    macro = read_macro_snapshot(root, source_commit='SYNTHETIC-INPUT', source=macro_source)
    versions = dict(target='1', funding='TEST-FUNDING', market=macro['digest'], policy='TEST-POLICY')
    snap_version = snapshot['source_sha256']
    context = dict(client_id=client, analysis_permission='ANALYZE_ONLY',
                   expected_versions=versions.copy(), snapshot_version=snap_version,
                   snapshot_digest=digest(snapshot), target_hash=target['target_hash'],
                   approved_document_target_source=approved['trusted_approved_target_source'],
                   holdings_completeness=dict(state='COMPLETE', source_reference='SYNTHETIC-COMPLETE',
                       snapshot_digest=snapshot['payload_digest'], account_key=owner['account'], as_of=OLDER))
    seed = dict(schema_version='Family.W5.request.v1', client_id=client, owner=owner,
                analysis_permission='ANALYZE_ONLY', trade_authorization='NONE',
                client_snapshot=dict(payload=snapshot, digest=digest(snapshot),
                                     snapshot_version=snap_version, as_of=OLDER),
                expected_versions=versions.copy(), confirmed_target=target)
    binding = dict(client_id=client, owner=owner, evaluation_at=EVALUATED.isoformat(),
                   run_id='SYNTHETIC-SELECT04', source_db_sha256=snap_version, macro_snapshot=macro)
    source = descriptor(folder, 'classification.md', '\n'.join(
        list(FORMAL_CLASSES) + ['# 第四十九章｜VT／VWRA型',
            'MA_RECLAIM_N HISTOGRAM_CONTRACTING RSI<30 20日收盤新高'] +
        [f'| {n} | synthetic_field_{n} | a | b | c | Optional | Yes | Synthetic |'
         for n in range(1, 50)]))
    source['source_reference'] = 'TEST-CLASSIFICATION'
    approval = descriptor(folder, 'approval.json', dict(
        schema_version='Family.W8.Menu04AccountApproval.v1', owner=owner,
        source_db_sha256=snap_version, effective_at=APPROVED,
        cash_snapshot_id='TEST-APPROVED', source_reference='TEST-OWNER-APPROVAL', available_cash='800'))
    return {'request_seed': seed, 'context_seed': context,
            'source_commit': 'SYNTHETIC-INPUT', 'classification_source': source,
            'cash_policy': dict(schema_version='Family.W8.CashTrialPolicy.v1',
                                missing_cash_value='0', source_reference='SYNTHETIC'),
            'run_binding': binding, 'broker_snapshot_source': order_descriptor,
            'approved_account_planning_source': approval, 'analyze_all': another_symbol}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', nargs='?', type=Path, default=Path(__file__).resolve().parents[1])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--baseline-orders', action='store_true')
    mode.add_argument('--baseline-fill', action='store_true',
                      help='Reproduce the same-day partial-fill bug with the official .7 runtime.')
    parser.add_argument('--account', choices=ALIASES, default='AR')
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        root = folder / 'distribution'
        shutil.copytree(args.runtime.resolve() / '系統工程', root / '系統工程',
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(args.runtime.resolve() / 'menu04_release.py', root / 'menu04_release.py')
        if args.baseline_orders:
            # The prior package's internal lock references older patch versions.
            # Re-pin its unchanged official bytes only within this temporary replay.
            dep_lock = root / '系統工程/Family/W5/dependency_lock.json'
            records = json.loads(dep_lock.read_text())
            for record in records:
                raw = (root / record['path']).read_bytes()
                record['sha256'] = sha256(raw).hexdigest()
                record['sha'] = sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
            dep_lock.write_text(json.dumps(records, ensure_ascii=False))
        history = root / 'data/market_history/global'
        history.mkdir(parents=True)
        dates = [(EVALUATED.date() - timedelta(days=i)).isoformat() for i in range(21, 0, -1)]
        for symbol in ('VT', 'SPY'):
            descriptor(history, f'{symbol}.csv', 'Date,Open,High,Low,Close,Volume\n' + ''.join(
                f'{day},100,101,99,100,100000\n' for day in dates))
        descriptor(history, 'manifest.json', {'items': {symbol: dict(status='OK',
            rows=len(dates), latest_observation=dates[-1], last_verified_utc=TODAY)
            for symbol in ('VT', 'SPY')}})
        sys.path[:0] = [str(root), str(root / '系統工程/Family/W5'),
                        str(root / '系統工程/Family/W8')]
        run_cases(root, folder, args.account, args.baseline_orders, baseline_fill=args.baseline_fill)


def run_cases(root, folder, account, baseline_mode, *, baseline_fill=False):
    from family_input import TABLES, read_snapshot
    from menu04_release import RELEASE_VERSION, select04

    client_id = 'fam_' + sha256(account.encode()).hexdigest()[:32]
    owner = dict(client_id=client_id, account='SYNTHETIC-' + account,
                 broker='IBKR', currency='USD', funding_domain='INVESTMENT')
    database = make_database(folder, client_id, ALIASES[account], owner, TABLES)
    snapshot = read_snapshot(database, expected_client_id=client_id)
    initial = database.read_bytes()
    multi_folder = folder / 'multi'
    multi_folder.mkdir()
    multi_database = make_database(multi_folder, client_id, ALIASES[account], owner, TABLES, another_symbol=True)
    multi_snapshot = read_snapshot(multi_database, expected_client_id=client_id)
    multi_initial = multi_database.read_bytes()
    sale = dict(order_id=1, symbol='VT', contract_id=1002, account=owner['account'],
                side='SELL', total_shares_qty=5, cum_shares_qty=0, remaining_shares_qty=5,
                order_status='SUBMITTED', order_time=YESTERDAY)
    partial_sale = {**sale, 'order_status': 'PARTIALLY_FILLED',
                    'cum_shares_qty': 2, 'remaining_shares_qty': 3}
    order_state = {'broker_snapshot_id': 'BROKER-STATE-AFTER-FILL', 'account': owner['account']}
    before = {'quantity': '5', 'position_retrieval': BEFORE_FILL,
              'position_data': {'broker_snapshot_id': 'BROKER-STATE-BEFORE-FILL', 'account': owner['account']}}
    matched = {'position_retrieval': AFTER_FILL, 'position_data': order_state, 'order_data': order_state}
    completed_fill = {'trade_id': 'SYNTHETIC-TRADE-1', 'order_id': 1, 'symbol': 'VT',
                      'side': 'SELL', 'size': '2', 'currency': 'USD', 'account': owner['account'],
                      'trade_time': TRADE_TIME}
    post_trade = {'quantity': '3', 'position_retrieval': AFTER_FILL,
                  'position_data': {'position_as_of': TODAY}, 'trades': [completed_fill]}
    cases = [
        ('today-empty', TODAY, [], {}, 500),
        ('today-rechecked-working-sale', TODAY, [sale], {}, 1000),
        ('yesterday-receipt', YESTERDAY, [sale], {}, 1000 if baseline_mode else None),
    ]
    if not baseline_mode:
        cases += [
            ('missing-retrieval-time', None, [sale], {}, None),
            ('future-retrieval-time', FUTURE, [sale], {}, None),
            ('wrong-account', TODAY, [sale], {'account': 'SYNTHETIC-OTHER'}, None),
            ('wrong-currency', TODAY, [sale], {'currency': 'TWD'}, None),
            ('cancelled', TODAY, [{**sale, 'order_status': 'CANCELLED'}], {}, 500),
            ('partially-filled-aligned-five-shares', TODAY, [partial_sale], matched, 800),
            ('same-day-position-before-fill', TODAY, [partial_sale],
             {**before, 'order_data': order_state}, 800 if baseline_fill else None),
            ('same-day-position-after-fill', TODAY, [partial_sale],
             {**matched, 'quantity': '3'}, 1000),
        ]
        if not baseline_fill:
            cases += [
                ('partial-fill-without-proof', TODAY, [partial_sale], {}, None),
                ('same-retrieval-is-not-proof', TODAY, [partial_sale],
                 {'position_retrieval': TODAY}, None),
                ('same-day-trade-confirmed-in-position', TODAY, [partial_sale], post_trade, 1000),
                ('trade-has-retrieval-time-only', TODAY, [partial_sale], {**post_trade, 'trades': [
                    {key: val for key, val in completed_fill.items() if key != 'trade_time'} | {'retrieved_at': TODAY}]}, None),
                ('trade-after-position-state', TODAY, [partial_sale],
                 {**post_trade, 'position_data': {'position_as_of': BEFORE_FILL}}, None),
                ('other-same-symbol-trade-between-states', TODAY, [partial_sale],
                 {**post_trade, 'position_data': {'position_as_of': TRADE_TIME}, 'trades': [completed_fill,
                  {**completed_fill, 'order_id': 2, 'trade_id': 'SYNTHETIC-TRADE-2', 'trade_time': TODAY}]}, None),
                ('trade-from-other-account', TODAY, [partial_sale],
                 {**post_trade, 'trades': [{**completed_fill, 'account': 'OTHER'}]}, None),
                ('trade-in-other-currency', TODAY, [partial_sale],
                 {**post_trade, 'trades': [{**completed_fill, 'currency': 'TWD'}]}, None),
                ('matched-state-with-other-account-position', TODAY, [partial_sale],
                 {**matched, 'quantity': '3', 'position_data': {**order_state, 'account': 'OTHER'}}, None),
                ('aligned-without-a-fill', TODAY, [sale], matched, 1000),
                ('unreconciled-vt-does-not-silence-spy', TODAY, [partial_sale],
                 {**before, 'order_data': order_state, 'another_symbol': True}, None),
            ]
    for case, time, orders, scope, expected in cases:
        path = folder / case
        path.mkdir()
        another_symbol = scope.get('another_symbol', False)
        source_db, source_snapshot, source_bytes = (
            (multi_database, multi_snapshot, multi_initial) if another_symbol
            else (database, snapshot, initial))
        work = SyntheticWork(account, client_id, source_db)
        receipt = broker_receipt(path, owner, source_snapshot, time, orders, **scope)
        config = native_configuration(root, path, source_snapshot, owner, receipt, another_symbol=another_symbol)
        # The agreed stage target is an independent input to this order regression.
        with patch('current_analysis_delivery.current_judgment', return_value=deepcopy(FIXED_JUDGMENT)):
            result = select04(work, work_dir=path / 'run', fetch_drive=work.fetch,
                              menu04={'native_source_config': config})
        assert result['menu04_release_version'] == RELEASE_VERSION
        assert result['result']['trade_action'] == 'NO_TRADE'
        assert work.reads == [work.files.ledger_id] and source_db.read_bytes() == source_bytes
        report = result['result']
        rows = {p['symbol']: p for p in report['analysis_result']['positions']}
        assert set(rows) == ({'VT', 'SPY'} if another_symbol else {'VT'})
        if another_symbol:
            other = rows['SPY']['current_analysis']['recommendation']
            assert Decimal(rows['SPY']['holding']['quantity']) == 5
            assert Decimal(other['order_adjusted_reference_gap']['positive_gap_amount']) == 500
        row = rows['VT']
        recommendation = row['current_analysis']['recommendation']
        quantity = Decimal(scope.get('quantity', '5'))
        assert row['symbol'] == 'VT' and Decimal(row['holding']['quantity']) == quantity
        if scope.get('position_retrieval') and not baseline_fill and not baseline_mode:
            assert row['holding']['observed_at'] == scope['position_retrieval']
        assert Decimal(recommendation['confirmed_position_amount']) == quantity * 100
        assert Decimal(report['cash_trial']['decimal_values']['available']) == 800
        assert report['canonical_result'] is None and report['trade_authorization'] == 'NONE'
        adjusted = recommendation['order_adjusted_reference_gap']
        if expected is None:
            assert adjusted is None, (case, adjusted)
            assert 'active_orders_and_fill_reconciliation' in recommendation['missing_fields']
            assert recommendation['buy_gap_amount'] is None
            assert Decimal(recommendation['confirmed_holdings_component']['positive_gap_amount']) == 1000 - quantity * 100
            if case == 'other-same-symbol-trade-between-states':
                statement = '成交是否已反映在持倉仍待核對'
                for fmt in ('markdown', 'html'):
                    assert statement in report['recommendation_report'][fmt], fmt
        else:
            assert adjusted is not None, (case, recommendation['missing_fields'], row['issues'][:1])
            assert Decimal(adjusted['positive_gap_amount']) == expected, (case, adjusted)
        print(f"{account} {RELEASE_VERSION} {case}: "
              f"holding {quantity}, cash USD 800, order-adjusted reference {expected if expected is not None else 'PENDING'}"
              + (', SPY reference USD 500' if another_symbol else ''))


if __name__ == '__main__':
    main()
