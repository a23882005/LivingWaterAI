"""Read the Menu 06 and 11 cash cases through the published 04 select04 entry."""
import argparse
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def exercise(root, folder, case, sample, fx):
    from family_input import digest, read_snapshot
    from menu04_release import RELEASE_VERSION, select04

    account = next(key for key, value in sample.ALIASES.items() if case['household'] == value)
    db_path, client, owner, _, _, config = fx.configure(root, folder, fx.CASES[2], account)
    evaluated = sample.EVALUATED
    shift = evaluated - datetime.fromisoformat(case['evaluation_at'])
    cash = case['cash_rows']
    fields = tuple(cash[0])
    with sqlite3.connect(db_path) as db:
        if 'position_quantity' in case:
            db.execute('UPDATE portfolio_position SET quantity_decimal=?', (case['position_quantity'],))
        db.execute('DROP VIEW cash_available_view')
        db.execute('DROP TABLE cash_balance_snapshot')
        columns = ','.join(f'{key} ' + ('INTEGER' if key.endswith('_minor') or key == 'version' else 'TEXT')
                           for key in fields)
        db.execute(f'CREATE TABLE cash_balance_snapshot ({columns})')
        for row in cash:
            row.update(client_id=client, account_key=owner['account'])
            for key in ('as_of_utc', 'reconciled_at_utc'):
                if row[key]:
                    row[key] = (datetime.fromisoformat(row[key]) + shift).isoformat()
            db.execute(f'INSERT INTO cash_balance_snapshot VALUES ({",".join("?" for _ in fields)})',
                       [row[key] for key in fields])
        if case.get('buy_clocks'):
            db.execute('CREATE TABLE family_buy_cash_clock (cash_snapshot_id TEXT PRIMARY KEY, observed_at_utc TEXT)')
            db.executemany('INSERT INTO family_buy_cash_clock VALUES (?,?)',
                           [(key, (datetime.fromisoformat(at) + shift).isoformat())
                            for key, at in case['buy_clocks'].items()])
        db.execute("""CREATE VIEW cash_available_view AS SELECT *,
            CASE WHEN data_state='VERIFIED' THEN 'VERIFIED' ELSE 'NEEDS_REVIEW' END AS available_state,
            CASE WHEN data_state='VERIFIED'
                THEN normalized_settled_minor-pending_payable_minor-reserved_minor END AS available_minor
            FROM cash_balance_snapshot""")
    snapshot = read_snapshot(db_path, expected_client_id=client)
    snap = snapshot['source_sha256']
    context, request, binding = (config[k] for k in ('context_seed','request_seed','run_binding'))
    context.update(snapshot_version=snap, snapshot_digest=digest(snapshot))
    context['holdings_completeness']['snapshot_digest'] = snapshot['payload_digest']
    request['client_snapshot'].update(payload=snapshot,digest=digest(snapshot),snapshot_version=snap)
    binding['source_db_sha256'] = snap
    config.pop('broker_snapshot_source')
    expected = case['expected']
    if expected is None:
        config.pop('approved_account_planning_source')
    else:
        a = config['approved_account_planning_source']
        approval = json.loads(Path(a['local_path']).read_text())
        approval.update(source_db_sha256=snap, available_cash=expected, cash_snapshot_id=case['snapshot_id'],
                        effective_at=evaluated.isoformat())
        config['approved_account_planning_source'] = sample.descriptor(folder,'approval.json',approval)

    work = sample.SyntheticWork(account,client,db_path)
    original = db_path.read_bytes()
    with patch('current_analysis_delivery.current_judgment', return_value=sample.FIXED_JUDGMENT):
        response = select04(work, work_dir=folder/'run', fetch_drive=work.fetch,
                            menu04={'native_source_config':config})
    assert response['menu04_release_version']==RELEASE_VERSION and db_path.read_bytes()==original
    assert work.reads == [work.files.ledger_id]
    result = response['result']
    assert result['trade_action']=='NO_TRADE' and result['trade_authorization']=='NONE'
    if 'position_quantity' in case:
        position, = result['analysis_result']['positions']
        assert Decimal(position['holding']['quantity']) == Decimal(case['position_quantity'])
    trial = result['cash_trial']
    assert trial['currency']=='TWD'
    if expected is None:
        assert 'available' not in trial['formal_sources'] and 'verified_cash_state' not in trial, trial
        assert Decimal(trial['decimal_values']['available'])==0
    else:
        assert Decimal(trial['decimal_values']['available'])==Decimal(expected), trial
        assert Decimal(str(trial['verified_cash_state']['available']))==Decimal(expected), trial
    return dict(household=case['household'], available=expected,
                status='NEEDS_REVIEW' if expected is None else 'VERIFIED')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('runtime',type=Path)
    p.add_argument('fixtures',type=Path)
    args=p.parse_args()
    results = {}
    with TemporaryDirectory() as directory:
        workspace = Path(directory)
        root = workspace / 'runtime'
        shutil.copytree(args.runtime, root, ignore=shutil.ignore_patterns('__pycache__'))
        family = root / '系統工程/Family'
        sys.path[:0] = [str(root), str(family/'W5'), str(family/'W8'), str(root/'tests')]
        import verify_menu04_order_receipt_entry as sample
        import verify_menu04_target_fx as fx
        from formal_mode_analysis import native
        native(root)
        history = root / 'data/market_history/global'
        history.mkdir(parents=True, exist_ok=True)
        dates = [(sample.EVALUATED.date() - sample.timedelta(days=i)).isoformat()
                 for i in range(21, 0, -1)]
        symbol = '0050.TW'
        sample.descriptor(history, f'{symbol}.csv', 'Date,Open,High,Low,Close,Volume\n' +
                          ''.join(f'{d},100,101,99,100,100000\n' for d in dates))
        sample.descriptor(history, 'manifest.json', {'items': {symbol: dict(status='OK',
            rows=len(dates), latest_observation=dates[-1], last_verified_utc=sample.TODAY)}})
        for p in sorted(args.fixtures.glob('*.json')):
            folder = workspace / p.stem
            folder.mkdir()
            results[p.stem] = exercise(root, folder, json.loads(p.read_text()), sample, fx)
    assert results, "NO_CASH_DELIVERY_FIXTURES"
    print(json.dumps(results,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
