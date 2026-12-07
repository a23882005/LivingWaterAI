from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

baseline = '--baseline' in sys.argv
roots = [arg for arg in sys.argv[1:] if not arg.startswith('--')]
root = Path(roots[0]).resolve() if roots else Path(__file__).resolve().parents[1]
family = root / '系統工程' / 'Family'
sys.path[:0] = [str(family / 'W5'), str(family / 'W8')]
from family_input import TABLES, read_snapshot
from member_settled_funding import from_approved_account
from menu04_account_approval import read as read_approval
from native_asset_source import cash_trial

owner = dict(client_id='fam_' + '1' * 32, account='TEST-IBKR', currency='USD',
             broker='IBKR', funding_domain='INVESTMENT')
approved_at = '2026-12-07T19:15:00+08:00'
evaluation_at = '2026-12-07T20:00:00+08:00'
policy = {'schema_version': 'Family.W8.CashTrialPolicy.v1', 'missing_cash_value': '0',
          'source_reference': 'SYNTHETIC'}
client_id = owner['client_id']

def database(folder, extra=(), include_approved=True):
    db_path = folder / 'synthetic.sqlite'
    columns = {
        'portfolio_account': 'client_id TEXT,account_key TEXT,account_currency TEXT',
        'cash_balance_snapshot': 'client_id TEXT,account_key TEXT,cash_snapshot_id TEXT,currency_code TEXT,'
                                 'as_of_utc TEXT,version INTEGER,reported_cash_minor INTEGER,'
                                 'data_state TEXT,reserved_minor INTEGER',
        'currency_registry': 'currency_code TEXT,minor_digits INTEGER',
    }
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE family_member_identity (client_id TEXT, family_alias TEXT)')
        db.execute('INSERT INTO family_member_identity VALUES (?, ?)', (client_id, 'TEST'))
        for table in TABLES:
            db.execute(f'CREATE TABLE {table} ({columns.get(table, "client_id TEXT")})')
        db.execute('INSERT INTO portfolio_account VALUES (?, ?, ?)', (client_id, owner['account'], 'USD'))
        db.execute("INSERT INTO currency_registry VALUES ('USD', 2)")
        records = ([('APPROVED', approved_at, 1, 80000, 0)] if include_approved else []) + list(extra)
        db.executemany('INSERT INTO cash_balance_snapshot VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [(client_id, owner['account'], id_, 'USD', date, vers, amount, 'VERIFIED', reserve)
             for id_, date, vers, amount, reserve in records])
        db.execute("CREATE VIEW cash_available_view AS SELECT *, 'VERIFIED' AS available_state, "
                   "reported_cash_minor - reserved_minor AS available_minor FROM cash_balance_snapshot")
    return db_path, read_snapshot(db_path, expected_client_id=client_id)

def case(extra=(), *, approve=True, include_approved=True, explicit_at=evaluation_at):
    with TemporaryDirectory() as folder:
        folder = Path(folder)
        db, snapshot = database(folder, extra, include_approved)
        req = dict(client_id=client_id, owner=owner, run_id='CASH-CUTOFF', trade_authorization='NONE',
                   evaluation_at=evaluation_at, client_snapshot={'payload':snapshot})
        settlement = None
        if approve:
            data = dict(schema_version='Family.W8.Menu04AccountApproval.v1', owner=owner,
                        source_db_sha256=snapshot['source_sha256'], effective_at=approved_at,
                        cash_snapshot_id='APPROVED', source_reference='TEST-APPROVAL', available_cash='800')
            payload = json.dumps(data).encode()
            path = folder / 'approval.json'
            path.write_bytes(payload)
            approval = read_approval({'local_path':str(path),'sha256':sha256(payload).hexdigest()}, req, db_path=db)
            assert approval['available_cash']=='800' and approval['cash_snapshot_id']=='APPROVED'
            settlement = from_approved_account(req,approval)
        args = dict(db_path=db, run_id=req['run_id'], settlement_proof=settlement)
        if not baseline and explicit_at is not None:
            args['evaluation_at'] = explicit_at
        before = db.read_bytes()
        try:
            return cash_trial(snapshot, owner, policy, **args)
        finally:
            assert db.read_bytes() == before

def assert_error(fn, expected):
    try:
        fn()
    except (ValueError, PermissionError) as error:
        assert str(error) == expected, (str(error), expected)
    else:
        raise AssertionError('Expected '+expected)

def amount(result, *wanted):
    values = result['decimal_values']
    assert values is not None, result['issues']
    assert tuple(Decimal(values[key]) for key in ('available','total','reserved')) == tuple(wanted), values

future = ('FUTURE', '2026-12-07T20:01:00+08:00', 2, 50000, 500)
before = ('BEFORE', '2026-12-07T19:59:00+08:00', 2, 50000, 0)
amount(case(), 800, 800, 0)
assert_error(lambda:case([before]), 'MENU04_APPROVED_CASH_SNAPSHOT_MISMATCH')
if baseline:
    assert_error(lambda:case([future]), 'MEMBER_NET_CASH_AVAILABLE_CONFLICT')
    print('.5 reproduced: 19:59 approval rejected; 20:01 causes false available-cash conflict.')
    sys.exit()

with_future = case([future])
amount(with_future, 800, 800, 0)
assert with_future['formal_sources']['total']['cash_snapshot_id'] == 'APPROVED'
assert with_future['confirmed_net_settlement']['cash_record_ids'] == ['APPROVED']
print('20:01: available USD 800, total USD 800, reserved USD 0.')
amount(case([('FUTURE-Z','2026-12-07T12:01:00Z',2,50000,0)]), 800, 800, 0)
print('20:01 expressed in UTC: excluded.')
print('19:59: stale approval rejected.')
assert_error(lambda:case([('BOUNDARY','2026-12-07T12:00:00Z',2,50000,0)]),
             'MENU04_APPROVED_CASH_SNAPSHOT_MISMATCH')
print('20:00 exactly: eligible; stale approval rejected.')
amount(case([before,future],approve=False), 500, 500, 0)
print('Without approval: available and total both follow the valid 19:59 row.')
amount(case([future],approve=False,include_approved=False), 0, 0, 0)
print('Future-only ledger without approval: no future cash evidence used.')
amount(case([('WITHIN-Z','2026-12-07T11:59:00Z',2,50000,400)],approve=False), 496, 500, 4)
print('Timezone-aware ordering: the later UTC-formatted ledger row supplies all three fields.')
amount(case([future],explicit_at=None), 800, 800, 0)
print('Legacy direct test with approval proof: inherits the proof cutoff.')
assert_error(lambda:case([future],explicit_at='2026-12-07T20:02:00+08:00'),
             'MEMBER_NET_CASH_TRIAL_MISMATCH')
print('Different cutoff from approval proof: rejected.')
