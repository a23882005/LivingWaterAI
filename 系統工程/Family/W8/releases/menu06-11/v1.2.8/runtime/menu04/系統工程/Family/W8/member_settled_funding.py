"""Use the member's confirmed net cash without deriving gross balances or allocating it twice."""
from decimal import Decimal

from family_input import digest
from member_market_source import time
from owner_current_business import logical_portfolio, read as read_business
from owner_financial_confirmation import read as read_cash


def for_account(request, accepted, business, broker=None):
    if not accepted or not business:
        return None
    snapshot = request['client_snapshot']['payload']
    owner = request['owner']
    for source in (accepted, business):
        if (any(source.get(k) != request[k] for k in ('client_id', 'run_id', 'evaluation_at'))
                or source.get('source_db_sha256') != snapshot['source_sha256']
                or source.get('digest') != digest({k:v for k,v in source.items() if k != 'digest'})):
            raise PermissionError('MEMBER_SETTLED_CASH_BINDING')
    if (accepted['target_version'] != request['confirmed_target']['target_version']
            or accepted['settlement_status'] != 'OWNER_CONFIRMED_SETTLED'
            or request.get('trade_authorization') != 'NONE'
            or owner['client_id'] != snapshot['client_id'] or owner['client_id'] != request['client_id']):
        raise PermissionError('MEMBER_SETTLED_CASH_SCOPE')
    books = logical_portfolio(request, accepted, business)['logical_accounts']
    selected = [b for b in books if b['owner'] == owner and not b.get('source_representation_alias_of')]
    if not selected:
        return None
    if len(selected) != 1:
        raise ValueError('MEMBER_SETTLED_CASH_ACCOUNT_AMBIGUOUS')
    book = selected[0]
    value = Decimal(book['cash_amount'])
    if not value.is_finite() or value < 0 or not book['cash_record_ids']:
        raise ValueError('MEMBER_SETTLED_CASH_RECORD_INVALID')
    proof = {'client_id':request['client_id'], 'run_id':request['run_id'], 'evaluation_at':request['evaluation_at'],
             'source_db_sha256':snapshot['source_sha256'], 'owner':dict(owner), 'net_available':str(value),
             'settlement_status':'SETTLED', 'cash_record_ids':list(book['cash_record_ids']),
             'income_or_margin_added':False, 'cash_source_sha256':accepted['source']['source_sha256'],
             'business_source_sha256':business['source_sha256'], 'broker_total':None, 'broker_settled_cash':None,
             'broker_source':None, 'usable_for_budget_split':False}
    if broker is not None:
        if (broker['owner'] != owner or broker['run_id'] != request['run_id']
                or broker['client_id'] != owner['client_id'] or broker['database_written'] is not False
                or broker['trade_action'] != 'NO_TRADE' or broker['source_db_sha256'] != snapshot['source_sha256']
                or time(broker['captured_at']) > time(request['evaluation_at'])):
            raise PermissionError('MEMBER_SETTLED_CASH_BROKER_BINDING')
        total = Decimal(broker['cash']['total'])
        settled = Decimal(broker['cash']['settled_cash_observation'])
        if value > total or value > settled:
            raise ValueError('MEMBER_NET_CASH_EXCEEDS_OBSERVED_SETTLED_CASH')
        proof.update(broker_total=str(total), broker_settled_cash=str(settled), broker_source=broker['source_descriptor_digest'])
    from menu04_account_approval import domestic_cash_details
    domestic = domestic_cash_details(snapshot, owner, time(request['evaluation_at']))
    if domestic:
        usable = domestic['usable_investment_minor']
        if usable is None:
            return None
        digits = next(row['minor_digits'] for row in snapshot['tables']['currency_registry']
                      if row['currency_code'] == owner['currency'])
        proof.update(net_available=str(min(value, Decimal(usable).scaleb(-digits))),
                     domestic_investment=domestic, currency_minor_digits=digits)
    proof['digest'] = digest(proof)
    return proof


def from_sources(request, sources, broker):
    if sources is None:
        return None
    return for_account(request, read_cash(sources['cash'], request), read_business(sources['business'], request), broker)


def verify_trial(proof, snapshot, owner, run_id):
    if (proof['digest'] != digest({k:v for k,v in proof.items() if k != 'digest'})
            or proof['source_db_sha256'] != snapshot['source_sha256'] or proof['run_id'] != run_id or proof['owner'] != owner):
        raise PermissionError('MEMBER_NET_CASH_TRIAL_MISMATCH')


def trial_available(proof, raw, formal_sources):
    value = Decimal(proof['net_available'])
    domestic = proof.get('domestic_investment')
    account_available = (Decimal(domestic['account_available_minor']).scaleb(-proof['currency_minor_digits'])
                         if domestic else value)
    if raw['available'] is not None and Decimal(raw['available']) not in (value, account_available):
        raise ValueError('MEMBER_NET_CASH_AVAILABLE_CONFLICT')
    if raw['total'] is not None and value > Decimal(raw['total']):
        raise ValueError('MEMBER_NET_CASH_TOTAL_CONFLICT')
    raw['available'] = str(value)
    formal_sources['available'] = {'source_kind':'MEMBER_CONFIRMED_NET_AVAILABLE', 'receipt_digest':proof['digest'],
                                   'cash_record_ids':proof['cash_record_ids']}


def native_cash_values(proof):
    """The V75 typed balances preserve unavailable gross components."""
    from v75_runtime.models import MoneyValue
    from v75_runtime.enums import SettlementState
    def typed(value):
        if value is None:
            entry = {'status':'UNKNOWN'}
        else:
            entry = {'status':'KNOWN','value':{'amount':value,'currency':proof['owner']['currency']}}
        return MoneyValue.model_validate(entry).model_dump(mode='json')
    return {'broker_cash_available':typed(proof['net_available']), 'broker_cash_total':typed(proof['broker_total']),
            'broker_cash_unsettled':typed(None),'broker_cash_reserved':typed(None),
            'funding_settlement_status':SettlementState(proof['settlement_status']).value,
            'bond_executable_budget':None,'receipt':proof}


def from_approved_account(request, approval, broker=None):
    """Use the approved W1 cash observation without asserting other broker balances."""
    owner = request['owner']
    value = Decimal(approval['available_cash'])
    total = approval['cash_snapshot_total']
    if broker is not None:
        if (broker['owner'] != owner or broker['run_id'] != request['run_id']
                or broker['client_id'] != request['client_id'] or broker['database_written'] is not False
                or broker['trade_action'] != 'NO_TRADE'
                or broker['source_db_sha256'] != approval['source_db_sha256']
                or time(broker['captured_at']) > time(request['evaluation_at'])):
            raise PermissionError('MEMBER_SETTLED_CASH_BROKER_BINDING')
        if time(broker['captured_at']) < time(approval['effective_at']):
            broker = None
    if broker is not None:
        total = Decimal(broker['cash']['total'])
        if value > total or value > Decimal(broker['cash']['settled_cash_observation']):
            raise ValueError('MEMBER_NET_CASH_EXCEEDS_OBSERVED_SETTLED_CASH')
    proof = {
        'client_id': request['client_id'], 'run_id': request['run_id'],
        'evaluation_at': request['evaluation_at'], 'source_db_sha256': approval['source_db_sha256'],
        'owner': dict(owner), 'net_available': str(value), 'settlement_status': 'SETTLED',
        'approved_account_cash_effective_at': approval['effective_at'],
        'cash_record_ids': [approval['cash_snapshot_id']], 'income_or_margin_added': False,
        'cash_source_sha256': approval['source_sha256'], 'business_source_sha256': None,
        'broker_total': str(total) if total is not None else None,
        'cash_snapshot_reserved': approval['cash_snapshot_reserved'],
        'broker_settled_cash': broker['cash']['settled_cash_observation'] if broker else None,
        'broker_source': broker['source_descriptor_digest'] if broker else None,
        'usable_for_budget_split': False,
    }
    if approval.get('domestic_investment'):
        tables = request['client_snapshot']['payload']['tables']
        digits = next(row['minor_digits'] for row in tables['currency_registry']
                      if row['currency_code'] == owner['currency'])
        proof.update(domestic_investment=approval['domestic_investment'], currency_minor_digits=digits)
    proof['digest'] = digest(proof)
    return proof
