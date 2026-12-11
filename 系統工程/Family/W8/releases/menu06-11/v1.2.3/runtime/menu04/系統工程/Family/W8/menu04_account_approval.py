"""Bind the member's already approved planning inputs to the current ledger."""
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import sqlite3

from cash_observation import dated_cash_rows, investment_availability, latest_investment_total
from family_input import digest
from funding_guard import amount, owner_key
from member_market_source import read_json, time
from official_target_input import read_confirmed_weights


def latest_account_cash_rows(rows, owner, evaluated):
    """Return the newest account/currency cash observation within the run."""
    latest_rank = None
    latest = []
    scoped = (row for row in rows if row['account_key'] == owner['account']
              and row['currency_code'] == owner['currency']
              and row.get('client_id', owner['client_id']) == owner['client_id'])
    for observed, row in dated_cash_rows(scoped, evaluated):
        rank = (observed, row['version'])
        if latest_rank is None or rank > latest_rank:
            latest_rank = rank
            latest = [row]
        elif rank == latest_rank:
            latest.append(row)
    return latest


def account_cash_view(db_path, snapshot, owner, snapshot_id):
    """Read the account's W1 availability from the same sealed ledger row."""
    path = Path(db_path).resolve(strict=True)
    expected = snapshot['source_sha256']
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise PermissionError('CASH_TRIAL_DB_MISMATCH')
    rows = []
    if snapshot_id is not None:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA query_only=ON')
            rows = [dict(row) for row in db.execute(
                'SELECT * FROM cash_available_view WHERE client_id=? AND account_key=? '
                'AND currency_code=? AND cash_snapshot_id=?',
                (snapshot['client_id'], owner['account'], owner['currency'], snapshot_id))]
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise PermissionError('CASH_TRIAL_DB_CHANGED')
    if len(rows) > 1:
        raise ValueError('CASH_TRIAL_AVAILABLE_SOURCE_AMBIGUOUS')
    return rows[0] if rows else None


def domestic_cash_details(snapshot, owner, evaluated, cash=None):
    tables = snapshot['tables']
    scope = (owner['client_id'], owner['account'], owner['currency'])
    total = latest_investment_total(tables.get('family_domestic_investment_total', ()), scope, evaluated)
    if total is None:
        return None
    if cash is None:
        latest = latest_account_cash_rows(tables['cash_balance_snapshot'], owner, evaluated)
        if len(latest) == 1:
            cash = next((row for row in tables.get('domestic_cash_availability', ())
                         if row['cash_snapshot_id'] == latest[0]['cash_snapshot_id']
                         and row['account_key'] == scope[1] and row['currency_code'] == scope[2]), None)
    return investment_availability(total, cash)


def read(source, request, *, db_path=None):
    if source is None:
        return None
    data = read_json(source)
    snapshot = request['client_snapshot']['payload']
    owner = data['owner']
    if (
        data.get('schema_version') != 'Family.W8.Menu04AccountApproval.v1'
        or snapshot['client_id'] != request['client_id'] or owner['client_id'] != request['client_id']
        or snapshot['source_sha256'] != data['source_db_sha256']
        or digest(snapshot['tables']) != snapshot['payload_digest']
        or request['trade_authorization'] != 'NONE'
        or not isinstance(data.get('source_reference'), str) or not data['source_reference'].strip()
    ):
        raise PermissionError('MENU04_APPROVED_ACCOUNT_SOURCE_MISMATCH')
    owner_key(owner)
    evaluated = time(request['evaluation_at'])
    if time(data['effective_at']) > evaluated:
        return None
    tables = snapshot['tables']
    accounts = [r for r in tables['portfolio_account'] if r['account_key'] == owner['account']]
    if len(accounts) != 1 or accounts[0].get('account_currency') not in (None, owner['currency']):
        raise PermissionError('MENU04_APPROVED_ACCOUNT_SCOPE')
    if request['owner'].get('account') and not matches_owner(data, request['owner']):
        return None
    current = latest_account_cash_rows(tables['cash_balance_snapshot'], owner, evaluated)
    if not current:
        raise ValueError('MENU04_APPROVED_CASH_SNAPSHOT_REQUIRED')
    digits = [r['minor_digits'] for r in tables['currency_registry'] if r['currency_code'] == owner['currency']]
    if len(current) != 1 or len(digits) != 1 or current[0]['cash_snapshot_id'] != data['cash_snapshot_id']:
        raise PermissionError('MENU04_APPROVED_CASH_SNAPSHOT_MISMATCH')
    row = current[0]
    available = account_cash_view(db_path, snapshot, owner, row['cash_snapshot_id']) if db_path is not None else None
    if not available or available.get('available_state') != 'VERIFIED' or available.get('available_minor') is None:
        raise PermissionError('MENU04_APPROVED_CASH_AVAILABLE_UNVERIFIED')
    cash = amount(data['available_cash'])
    domestic = domestic_cash_details(snapshot, owner, evaluated, available)
    verified = amount(available['available_minor']).scaleb(-digits[0])
    usable = amount(domestic['usable_investment_minor']).scaleb(-digits[0]) if domestic else verified
    if cash not in (verified, usable):
        raise PermissionError('MENU04_APPROVED_CASH_AMOUNT_MISMATCH')
    display_cash = cash if cash == usable else usable
    balances = {
        key: str(amount(row[column]).scaleb(-digits[0]))
        if row.get('data_state') == 'VERIFIED' and row.get(column) is not None else None
        for key, column in (('cash_snapshot_total', 'reported_cash_minor'),
                            ('cash_snapshot_reserved', 'reserved_minor'))
    }
    policy = data.get('single_sgov_target')
    if policy is not None:
        target = read_confirmed_weights(snapshot, evaluation_at=request['evaluation_at'])
        weights = {} if target is None else {
            i['ticker']: a['weight_units'] for a, i in zip(target['allocations'], target['instruments'])
        }
        if (target is None or owner['currency'] != 'USD' or owner['broker'] != 'IBKR'
                or target['version']['version_no'] != policy['target_version']
                or weights.get('SGOV') != policy['weight_units']
                or type(policy['weight_units']) is not int or policy['weight_units'] <= 0
                or 'SPSB' in weights):
            raise PermissionError('MENU04_APPROVED_SGOV_TARGET_MISMATCH')
    return {
        'owner': owner, 'available_cash': str(display_cash), 'cash_snapshot_id': data['cash_snapshot_id'],
        'domestic_investment': domestic,
        **balances,
        'source_reference': data['source_reference'], 'source_db_sha256': data['source_db_sha256'],
        'source_sha256': source['sha256'], 'evaluation_at': request['evaluation_at'],
        'run_id': request['run_id'], 'single_sgov_target': policy, 'effective_at': data['effective_at'],
    }


def matches_owner(approval, owner):
    return all(approval['owner'][key] == owner.get(key) for key in ('client_id', 'account', 'broker', 'currency'))


def sgov_reference(approval, request, owner, targets, *, allow_converted_usd=False):
    if (approval is None or not matches_owner(approval, owner)
            or approval['single_sgov_target'] is None):
        return None
    target = request['confirmed_target']
    policy = approval['single_sgov_target']
    matches = [r for r in target['payload']['draft']['target_lines'] if r.get('ticker') == 'SGOV']
    if (approval['run_id'] != request['run_id'] or approval['evaluation_at'] != request['evaluation_at']
            or approval['source_db_sha256'] != request['client_snapshot']['payload']['source_sha256']
            or target.get('target_version') != policy['target_version'] or len(matches) != 1
            or Decimal(matches[0]['weight']['value']) * 1000000 != policy['weight_units']
            or len(targets) != 1 or targets[0]['asset_id'] != 'SGOV'):
        raise PermissionError('MENU04_APPROVED_SGOV_CURRENT_SCOPE')
    money = targets[0]['target_amount']
    expected = matches[0]['target_amount']
    if (money['currency'] != 'USD' or expected['value_state'] != 'KNOWN'
            or (expected['currency'] == 'USD' and amount(expected['amount']) != amount(money['amount']))
            or (expected['currency'] != 'USD' and not allow_converted_usd)):
        raise PermissionError('MENU04_APPROVED_SGOV_CURRENT_AMOUNT')
    return 'APPROVED-ACCOUNT:' + approval['source_sha256']
