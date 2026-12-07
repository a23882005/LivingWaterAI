"""Owner-bound read-only broker observations layered over an immutable DB.

The connector's account identity must be established separately. Margin funds
are retained as observations and never mapped to available brokerage cash.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo
import json,re
from family_input import digest


def time(value):
    at=datetime.fromisoformat(value.replace('Z','+00:00'))
    if at.utcoffset() is None:raise ValueError('BROKER_SOURCE_TIMEZONE_REQUIRED')
    return at


def number(value):
    if isinstance(value,bool) or value is None:raise ValueError('BROKER_SOURCE_NUMBER_REQUIRED')
    n=Decimal(str(value))
    if not n.is_finite():raise ValueError('BROKER_SOURCE_NONFINITE')
    return str(n)


def pinned(item):
    raw=Path(item['local_path']).read_bytes()
    if sha256(raw).hexdigest()!=item['sha256']:raise PermissionError('BROKER_SOURCE_BYTES_CHANGED')
    return json.loads(raw)


def response(item,method,*,original=None):
    if item.get('tool_name')!=method:raise PermissionError('BROKER_SOURCE_METHOD_MISMATCH')
    result=pinned(item) if original is None else original
    if result.get('status')!='fulfilled':raise ValueError('BROKER_SOURCE_CALL_FAILED')
    value=result['value']
    if value.get('isError') or not isinstance(value.get('structuredContent'),dict):
        raise ValueError('BROKER_SOURCE_RESULT_UNAVAILABLE')
    return value['structuredContent']


_ORDER_STATES = {
    'SUBMITTED': 'SUBMITTED', 'PRESUBMITTED': 'SUBMITTED', 'OPEN': 'OPEN',
    'WORKING': 'OPEN', 'PARTIALLY_FILLED': 'PARTIAL_FILL', 'FILLED': 'FILLED',
    'CANCELLED': 'CANCELLED', 'CANCELED': 'CANCELLED', 'REJECTED': 'REJECTED',
    'EXPIRED': 'EXPIRED',
}
_TRADE_SIDES = {'BUY': 'BUY', 'BOT': 'BUY', 'SELL': 'SELL', 'SLD': 'SELL'}


def _order_identity(raw, held_by_symbol):
    """Read the contract from this account's order or match an older held contract."""
    label = raw.get('primary_description')
    symbol_pattern = r'[A-Z0-9][A-Z0-9.-]*'
    names = (raw.get('symbol'), raw.get('ticker'))
    labels = {value for value in names
              if isinstance(value, str) and re.fullmatch(symbol_pattern, value)}
    contract_values = [str(raw[k]) for k in ('contract_id', 'conid') if raw.get(k) is not None]
    if not any(name is not None for name in names) and isinstance(label, str) and label.split():
        tail = label.split()[-1]
        if (tail in held_by_symbol or re.fullmatch(r'(?:STK\s+)?' + symbol_pattern, label.strip())
                or (contract_values and re.fullmatch(symbol_pattern, tail))):
            labels.add(tail)
    contracts = {int(v) for v in contract_values if re.fullmatch(r'[1-9][0-9]*', v)}
    if len(labels) != 1 or len(contracts) > 1 or any(
            not re.fullmatch(r'[1-9][0-9]*', value) for value in contract_values):
        return None, None, labels, contracts
    symbol = next(iter(labels))
    contract = next(iter(contracts), held_by_symbol.get(symbol))
    return symbol, contract, labels, contracts


def _working_order_rows(raw_orders, positions, *, owner, account_id, captured):
    held_by_symbol = {row['symbol']: row['contract_id'] for row in positions}
    held_by_contract = {contract: symbol for symbol, contract in held_by_symbol.items()}
    symbols_by_contract = defaultdict(set)
    contracts_by_symbol = defaultdict(set)
    entries = []
    for symbol, contract in held_by_symbol.items():
        symbols_by_contract[contract].add(symbol)
        contracts_by_symbol[symbol].add(contract)
    for raw in raw_orders:
        raw = raw if isinstance(raw, dict) else {}
        symbol, contract, labels, contracts = _order_identity(raw, held_by_symbol)
        account_matches = all(raw.get(key) in (None, account_id)
                              for key in ('account', 'acct'))
        matches_holdings = (held_by_symbol.get(symbol, contract) == contract
                            and held_by_contract.get(contract, symbol) == symbol)
        entries.append((raw, symbol, contract, labels, contracts, account_matches, matches_holdings))
        if symbol and contract and account_matches and matches_holdings:
            symbols_by_contract[contract].add(symbol)
            contracts_by_symbol[symbol].add(contract)

    ids = Counter(str(raw['order_id']) for raw, *_ in entries if raw.get('order_id') is not None)
    parsed, issues = [], []
    unresolved_symbols = set()
    unrestricted_issue = False
    caveat = False
    for raw, symbol, contract, labels, contracts, account_matches, matches_holdings in entries:
        affected = labels | {candidate for cid in contracts for candidate in symbols_by_contract[cid]}
        try:
            oid = str(raw['order_id'])
            side = raw['side']
            total, filled, remaining = (number(raw[key]) for key in
                ('total_shares_qty', 'cum_shares_qty', 'remaining_shares_qty'))
            if (raw['order_id'] is None or not oid or isinstance(raw['order_id'], bool)
                    or ids[oid] != 1 or side not in ('BUY', 'SELL') or not account_matches
                    or time(raw['order_time']) > captured
                    or min(map(Decimal, (total, filled, remaining))) < 0
                    or Decimal(total) - Decimal(filled) != Decimal(remaining)):
                raise ValueError('BROKER_ORDER_EXPOSURE_CONFLICT')

            status = raw['order_status']
            replacement = status == 'REPLACED' and Decimal(remaining) > 0
            state = 'REPLACE_PENDING' if replacement else _ORDER_STATES.get(status)
            if state is None:
                raise ValueError('BROKER_ORDER_LIFECYCLE_MAPPING_REQUIRED')
            if (contract is None or not matches_holdings or len(symbols_by_contract[contract]) != 1
                    or len(contracts_by_symbol[symbol]) != 1
                    or raw.get('secType', raw.get('asset_class', 'STK')) != 'STK'
                    or raw.get('cashCcy', raw.get('currency', owner['currency'])) != owner['currency']):
                raise ValueError('BROKER_ORDER_CONTRACT_IDENTITY_UNRESOLVED')
            limit = raw.get('limit_price')
            parsed.append({'asset_id': symbol, 'contract_id': contract, 'order_intent_id': 'IBKR:' + oid,
                'side': side, 'state': state, 'order_qty': total, 'confirmed_filled_qty': filled,
                'remaining_qty': remaining, 'provider_status': status, 'order_time': raw['order_time'],
                'limit_price': number(limit) if limit not in (None, '') else None})
            caveat |= replacement
        except (ValueError, KeyError, TypeError, InvalidOperation, AttributeError) as error:
            issues.append(str(error))
            unresolved_symbols.update(affected)
            unrestricted_issue |= not affected

    return parsed, issues, None if unrestricted_issue else sorted(unresolved_symbols), caveat


def _order_observation_time(item, original, data, request, authorization, captured, evaluation):
    """Qualify the pinned retrieval, independently of order and bundle times."""
    retrieved = original.get('retrieved_at')
    if retrieved is None:
        raise ValueError('BROKER_ORDER_RECEIPT_TIME_MISSING')
    if not isinstance(retrieved, str):
        raise ValueError('BROKER_ORDER_RECEIPT_TIME_INVALID')
    if item.get('retrieved_at', retrieved) != retrieved:
        raise ValueError('BROKER_ORDER_RECEIPT_TIME_MISMATCH')
    try:
        observed = time(retrieved)
    except ValueError as cause:
        raise ValueError('BROKER_ORDER_RECEIPT_TIME_INVALID') from cause
    if observed > min(captured, evaluation):
        raise ValueError('BROKER_ORDER_RECEIPT_AFTER_CUTOFF')
    zone = ZoneInfo('Asia/Taipei')
    if (observed < time(authorization['recorded_at'])
            or observed.astimezone(zone).date() != evaluation.astimezone(zone).date()):
        raise ValueError('BROKER_ORDER_RECEIPT_STALE')

    if (authorization.get('owner') != request['owner']
            or authorization.get('client_id') != request['client_id']
            or not _receipt_matches(item, original, data, request, authorization, 'get_account_orders')):
        raise ValueError('BROKER_ORDER_RECEIPT_SCOPE_MISMATCH')
    return observed


def _receipt_matches(item, original, data, request, authorization, method):
    owner = request['owner']
    account = authorization.get('broker_account_id', owner['account'])
    expected = {
        'owner': owner, 'account': account, 'acct': account, 'account_id': account,
        'accountId': account, 'currency': owner['currency'], 'currency_code': owner['currency'],
        'cashCcy': owner['currency'], 'client_id': request['client_id'],
        'run_id': request['run_id'], 'method': method, 'arguments': item.get('arguments', {}),
    }
    return all(key not in evidence or evidence[key] == value
               for evidence in (item, original, data) for key, value in expected.items())


def _confirmed_execution_rows(item, request, authorization, captured, required_through):
    """Read actual execution times from the pinned, owner-bound trade response."""
    original = pinned(item)
    data = response(item, 'get_account_trades', original=original)
    received = original['retrieved_at']
    if (item.get('retrieved_at', received) != received
            or not required_through <= time(received) <= captured
            or not _receipt_matches(item, original, data, request, authorization, 'get_account_trades')
            or not isinstance(data.get('trades'), list)):
        raise ValueError('BROKER_POSITION_FILL_TRADE_SOURCE_UNVERIFIED')
    return data['trades'], time(received)


def _position_cutoff(original, data, captured):
    """A broker state cutoff is separate from when its response was fetched."""
    as_of = time(data['position_as_of'])
    if not as_of <= time(original['retrieved_at']) <= captured:
        raise ValueError('BROKER_POSITION_FILL_STATE_TIME_UNVERIFIED')
    return as_of


def _executions_match_order(order, trades, owner, account, position_as_of, order_received):
    """Match each execution to one order and to the broker's position cutoff."""
    order_id = order['order_intent_id'].removeprefix('IBKR:')
    matching = [trade for trade in trades if isinstance(trade, dict)
                and str(trade.get('order_id')) == order_id]
    seen = set()
    total = Decimal(0)
    for trade in matching:
        trade_id = trade.get('trade_id')
        try:
            executed = time(trade['trade_time'])
            size = Decimal(number(trade['size']))
            if (not isinstance(trade_id, str) or not trade_id.strip() or trade_id in seen
                    or trade.get('symbol') != order['asset_id']
                    or trade.get('currency') != owner['currency']
                    or any(trade.get(k) not in (None, account) for k in
                           ('account', 'acct', 'account_id', 'accountId'))
                    or any(trade.get(k) not in (None, order['contract_id'], str(order['contract_id']))
                           for k in ('contract_id', 'conid'))
                    or _TRADE_SIDES.get(trade.get('side')) != order['side'] or size <= 0
                    or not time(order['order_time']) <= executed <= min(position_as_of, order_received)):
                return False
        except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError):
            return False
        total += size
        seen.add(trade_id)
    return bool(seen) and total == Decimal(order['confirmed_filled_qty'])


def _changed_between_states(trades, contracts, owner, account, position_as_of, order_received):
    """Find same-account executions between the two observations."""
    start, end = sorted((position_as_of, order_received))
    changed = set()
    for trade in trades:
        if not isinstance(trade, dict) or trade.get('symbol') not in contracts:
            continue
        symbol = trade['symbol']
        contract = contracts[symbol]
        if (trade.get('currency') not in (None, owner['currency'])
                or any(trade.get(key) not in (None, account) for key in
                       ('account', 'acct', 'account_id', 'accountId'))
                or any(trade.get(key) not in (None, contract, str(contract)) for key in
                       ('contract_id', 'conid'))):
            continue
        try:
            if start < time(trade['trade_time']) <= end:
                changed.add(symbol)
        except (AttributeError, KeyError, TypeError, ValueError):
            changed.add(symbol)
    return changed


def _unreconciled_fills(orders, manifest, position_original, position_data, order_data,
                        request, authorization, captured, order_received):
    """Leave only the instruments with unproven position inclusion unresolved."""
    filled = [order for order in orders if Decimal(order['confirmed_filled_qty']) > 0
              or order['state'] == 'PARTIAL_FILL']
    if not filled:
        return set()
    affected = {order['asset_id'] for order in filled}
    if not _receipt_matches(manifest['positions'], position_original, position_data,
                            request, authorization, 'get_account_positions'):
        return affected
    state = position_data.get('broker_snapshot_id')
    if isinstance(state, str) and state.strip() and state == order_data.get('broker_snapshot_id'):
        return set()

    # A position receiving timestamp only proves when we got the response. Use
    # the broker's own position cutoff together with identified executions.
    if not manifest.get('trades'):
        return affected
    try:
        position_as_of = _position_cutoff(position_original, position_data, captured)
        trades, _ = _confirmed_execution_rows(manifest['trades'], request, authorization, captured,
                                              max(position_as_of, order_received))
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return affected
    owner = request['owner']
    account = authorization.get('broker_account_id', owner['account'])
    unreconciled = {order['asset_id'] for order in filled
                    if not _executions_match_order(order, trades, owner, account, position_as_of, order_received)}
    contracts = {order['asset_id']: order['contract_id'] for order in filled}
    return unreconciled | _changed_between_states(trades, contracts, owner, account,
                                                   position_as_of, order_received)


def _unreconciled_trade_rows(orders, positions, manifest, position_original, position_data,
                             request, authorization, captured, order_received, *, omitted_instrument=None):
    """A fill can be absent from, or newer than, the working-order snapshot."""
    source = manifest.get('trades')
    if not source:
        return set()
    try:
        trades, received = _confirmed_execution_rows(source, request, authorization, captured,
                                                     time(authorization['recorded_at']))
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        # The working list alone does not establish an additional execution.
        return set()

    cutoff = None
    if _receipt_matches(manifest['positions'], position_original, position_data,
                        request, authorization, 'get_account_positions'):
        try:
            cutoff = _position_cutoff(position_original, position_data, captured)
        except (AttributeError, KeyError, TypeError, ValueError):
            pass

    owner = request['owner']
    account = authorization.get('broker_account_id', owner['account'])
    contracts = {row['symbol']: row['contract_id'] for row in positions}
    omitted_symbol = None
    other_contracts = set()
    if omitted_instrument is not None:
        omitted_symbol = omitted_instrument['ticker']
        known_contract = omitted_instrument.get('broker_contract_id')
        if known_contract is None:
            known_contract = next((o['contract_id'] for o in orders if o['asset_id'] == omitted_symbol), None)
        other_contracts = {str(cid) for cid in contracts.values()}
        other_contracts.update(str(o['contract_id']) for o in orders if o['asset_id'] != omitted_symbol)
        contracts[omitted_symbol] = known_contract
    by_order_id = {order['order_intent_id'].removeprefix('IBKR:'): order for order in orders}
    today_query = (source.get('arguments') or {}).get('period', 'TODAY') == 'TODAY'
    unresolved = set()
    for trade in trades:
        if not isinstance(trade, dict):
            continue
        symbol = trade.get('symbol')
        trade_id = trade.get('trade_id')
        order_id = trade.get('order_id')
        side = trade.get('side')
        if (not isinstance(symbol, str) or symbol not in contracts
                or not isinstance(trade_id, str) or not trade_id.strip()
                or type(order_id) not in (int, str) or not str(order_id).strip()
                or trade.get('currency') != owner['currency']
                or not isinstance(side, str) or side not in _TRADE_SIDES
                or any(trade.get(key) not in (None, account) for key in
                       ('account', 'acct', 'account_id', 'accountId'))):
            continue
        contract = contracts[symbol]
        supplied_contracts = (trade.get('contract_id'), trade.get('conid'))
        if contract is not None and any(cid not in (None, contract, str(contract)) for cid in supplied_contracts):
            continue
        if symbol == omitted_symbol:
            trade_contracts = {str(cid) for cid in supplied_contracts if cid is not None}
            if (trade.get('client_id', request['client_id']) != request['client_id']
                    or len(trade_contracts) > 1 or trade_contracts & other_contracts
                    or any(not re.fullmatch(r'[1-9][0-9]*', cid) for cid in trade_contracts)):
                continue
        try:
            if Decimal(number(trade['size'])) <= 0:
                continue
        except (InvalidOperation, KeyError, TypeError, ValueError):
            continue
        order = by_order_id.get(str(order_id))
        if order is not None and (order['asset_id'] != symbol or str(order['contract_id']) != str(contract)
                                  or order['side'] != _TRADE_SIDES[side]
                                  or order['state'] not in ('SUBMITTED', 'OPEN', 'PARTIAL_FILL', 'REPLACE_PENDING')
                                  or Decimal(order['remaining_qty']) <= 0):
            continue
        try:
            executed = time(trade['trade_time'])
        except (AttributeError, KeyError, TypeError, ValueError):
            # The same-day trade response proves an execution occurred, but
            # its retrieval timestamp cannot place it before the position.
            position_unverified = order is None and (cutoff is None or cutoff < received)
            orders_unverified = order is not None and order_received < received
            if today_query and (position_unverified or orders_unverified):
                unresolved.add(symbol)
            continue
        if executed > received:
            continue
        if order is None:
            if cutoff is None or executed > cutoff:
                unresolved.add(symbol)
            continue
        if executed >= time(order['order_time']) and (
                executed > order_received or Decimal(order['confirmed_filled_qty']) == 0
                or (cutoff is not None and executed > cutoff)):
            unresolved.add(symbol)
    return unresolved


def read(request,source,*,registered_positions=(),analysis_focus_symbol=None):
    if source is None:return None
    manifest=pinned(source);owner=request['owner'];at=time(request['evaluation_at'])
    if (manifest.get('schema_version')!='Family.W5.ReadonlyBrokerSnapshot.v1'
        or manifest.get('client_id')!=request['client_id'] or manifest.get('owner')!=owner
        or manifest.get('source_db_sha256')!=request['client_snapshot']['payload']['source_sha256']):
        raise PermissionError('BROKER_SOURCE_OWNER_OR_DB_MISMATCH')
    authorization=pinned(manifest['owner_authorization'])
    if (authorization.get('schema_version')!='Family.W8.BrokerConnectionOwner.v1'
        or authorization.get('client_id')!=request['client_id'] or authorization.get('owner')!=owner
        or authorization.get('scope')!='READ_ONLY_RECONCILIATION_AND_ADVICE'
        or authorization.get('trade_authorization')!='NONE' or not authorization.get('source_reference')):
        raise PermissionError('BROKER_CONNECTION_OWNER_CONFIRMATION_REQUIRED')
    captured=time(manifest['captured_at'])
    if time(authorization['recorded_at'])>captured or captured>at:
        raise PermissionError('BROKER_SOURCE_FUTURE_CAPTURE')
    position_source = manifest['positions']
    position_original = pinned(position_source)
    position_data = response(position_source, 'get_account_positions', original=position_original)
    positions = position_data.get('positions')
    positions_at = position_source.get('retrieved_at')
    if positions_at is not None:
        if (positions_at != position_original.get('retrieved_at')
                or not time(authorization['recorded_at']) <= time(positions_at) <= captured):
            raise PermissionError('BROKER_POSITION_OBSERVATION_TIME_MISMATCH')
    if not isinstance(positions,list):raise ValueError('BROKER_COMPLETE_POSITIONS_REQUIRED')
    rows=[];ids=set();symbols=set()
    for raw in positions:
        symbol=raw['contract_description'].split()[0];cid=raw['contract_id']
        qty=number(raw['position'])
        if (raw.get('asset_class')!='STK' or raw.get('currency')!=owner['currency']
            or not isinstance(cid,int) or isinstance(cid,bool) or cid<=0
            or not re.fullmatch(r'[A-Z0-9][A-Z0-9.-]*',symbol)
            or cid in ids or symbol in symbols or Decimal(qty)<0):
            raise ValueError('BROKER_POSITION_IDENTITY_OR_SCOPE_INVALID')
        ids.add(cid);symbols.add(symbol)
        rows.append({'symbol':symbol,'contract_id':cid,'quantity':qty,
            'currency':raw['currency'],'market_price':number(raw['market_price']),
            'average_price':number(raw['average_price']),'raw_broker_position':deepcopy(raw)})
    coverage = None
    account_id = authorization.get('broker_account_id', owner['account'])
    if (position_data.get('positions_complete') is True
            and position_data.get('account') == account_id
            and position_data.get('currency') == owner['currency']
            and not (position_data.get('next_page_token') or position_data.get('nextPageToken'))
            and not any(position_data.get(key) for key in (
                'is_partial', 'partial', 'has_more', 'hasMore'))
            and manifest.get('run_id', request['run_id']) == request['run_id']
            and positions_at is not None
            and _receipt_matches(position_source, position_original, position_data,
                                 request, authorization, 'get_account_positions')):
        try:
            as_of = _position_cutoff(position_original, position_data, captured)
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        else:
            zone = ZoneInfo('Asia/Taipei')
            if (time(authorization['recorded_at']) <= as_of
                    and as_of.astimezone(zone).date() == at.astimezone(zone).date()):
                coverage = {'as_of': position_data['position_as_of'],
                    'source_sha256': position_source['sha256'], 'account': account_id,
                    'currency': owner['currency']}
    omitted_instrument = None
    if coverage and analysis_focus_symbol and analysis_focus_symbol not in symbols:
        omitted, confirmed = _omitted_position_evidence(registered_positions, owner, coverage, analysis_focus_symbol)
        if confirmed and omitted['source_instrument'].get('identity_state') in ('KNOWN', 'SOURCE_SYMBOL_ONLY'):
            omitted_instrument = omitted['source_instrument']
    balances=response(manifest['balances'],'get_account_balances').get('balances',[])
    selected=[b for b in balances if b.get('currency')==owner['currency']]
    if len(selected)!=1:raise ValueError('BROKER_CASH_CURRENCY_AMBIGUOUS')
    cash={'total':number(selected[0]['cash_balance']),
        'settled_cash_observation':number(selected[0]['settled_cash']),
        'available':None,'unsettled':None,'reserved':None,
        'available_cash_formula_inferred':False,'margin_funds_used_as_cash':False}
    if Decimal(cash['total'])<0:raise ValueError('BROKER_NEGATIVE_CASH_REQUIRES_MARGIN_CONTRACT')
    if manifest.get('summary'):
        cash['account_summary_observations']=response(manifest['summary'],'get_account_summary')
    order_source={'schema_version':'Family.W5.BrokerOrderExposure.v1',
        'client_id':request['client_id'],'run_id':request['run_id'],'owner':deepcopy(owner),
        'source_descriptor_digest':digest(source),'source_db_sha256':manifest['source_db_sha256'],
        'captured_at':manifest['captured_at'],'status':'UNKNOWN','active_orders':None,
        'complete_for_open_order_exposure':False,'lifecycle_fully_resolved':False,
        'source_reference':'IBKR.get_account_orders:working_only','issues':[]}
    if manifest.get('orders'):
        item=manifest['orders']
        mixed=(item.get('arguments')=={'show_completed':True}
            and item.get('source_mode')=='MIXED_HISTORY_OBSERVATIONS_ONLY')
        if item.get('arguments')!={'show_completed':False} and not mixed:
            raise PermissionError('BROKER_WORKING_ORDER_SCOPE_REQUIRED')
        order_source['source_reference']='IBKR.get_account_orders:show_completed=true' if mixed else 'IBKR.get_account_orders:working_only'
        try:
            original = pinned(item)
            if not isinstance(original, dict):
                raise ValueError('BROKER_ORDER_RECEIPT_INVALID')
            data = response(item, 'get_account_orders', original=original)
            capture_times = manifest.get('original_call_capture_times') or {}
            if ('orders' in capture_times
                    and capture_times['orders'] != original.get('retrieved_at')):
                raise ValueError('BROKER_ORDER_RECEIPT_TIME_MISMATCH')
            if manifest.get('run_id', request['run_id']) != request['run_id']:
                raise ValueError('BROKER_ORDER_RECEIPT_SCOPE_MISMATCH')
            observed = _order_observation_time(item, original, data, request, authorization, captured, at)
            order_source.update(as_of=original['retrieved_at'], receipt_sha256=item['sha256'],
                                receipt_time_verified=True)
            raw_orders = data.get('orders')
            if not isinstance(raw_orders,list):raise ValueError('BROKER_ORDER_LIST_REQUIRED')
            parsed, issues, unresolved_symbols, caveat = _working_order_rows(
                raw_orders, rows, owner=owner,
                account_id=authorization.get('broker_account_id', owner['account']),
                captured=observed)
            if not mixed:
                pending = _unreconciled_fills(parsed, manifest, position_original, position_data, data,
                                             request, authorization, captured, observed)
                pending |= _unreconciled_trade_rows(parsed, rows, manifest, position_original,
                                                     position_data, request, authorization, captured,
                                                     observed, omitted_instrument=omitted_instrument)
                if pending:
                    issues.append('BROKER_POSITION_FILL_RECONCILIATION_REQUIRED')
                    if unresolved_symbols is not None:
                        unresolved_symbols = sorted(set(unresolved_symbols) | pending)
                    order_source['unreconciled_fill_symbols'] = sorted(pending)
            order_source.update(active_orders=parsed, issues=issues,
                unresolved_order_symbols=unresolved_symbols,
                status=('BROKER_ORDER_OBSERVATIONS_ONLY' if mixed else
                        'BROKER_WORKING_EXPOSURE_PARTIAL' if issues else 'BROKER_WORKING_EXPOSURE_VERIFIED'),
                complete_for_open_order_exposure=not mixed and not issues,
                lifecycle_fully_resolved=not mixed and not issues and not caveat,
                exposure_scope=('MIXED_COMPLETED_QUERY__SUCCESSORS_AND_RELEASES_NOT_RECONCILED' if mixed else
                    'PARTIAL_BROKER_WORKING_ORDER_SNAPSHOT' if issues else
                    'CONSERVATIVE_REPLACEMENT_EXPOSURE' if caveat else 'BROKER_WORKING_ORDER_SNAPSHOT'))
            if mixed:order_source['original_query']={'show_completed':True}
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
            issue = str(error) if isinstance(error, ValueError) and str(error).startswith('BROKER_') else (
                'BROKER_ORDER_RECEIPT_UNVERIFIED')
            order_source['issues'].append(issue)
            if 'as_of' not in order_source:
                order_source['receipt_time_verified'] = False
            if not mixed:
                order_source.update(status='BROKER_WORKING_EXPOSURE_PARTIAL',
                                    unresolved_order_symbols=None)
    quality={}
    if manifest.get('report_reconciliation_quality') is True:
        raw_values=[r.get('market_value') for r in positions]
        complete=all(v is not None for v in raw_values)
        value=sum((Decimal(number(v)) for v in raw_values),Decimal(0)) if complete else None
        summary=cash.get('account_summary_observations') or {}
        gross=summary.get('gross_position_value')
        quality={'provider_snapshot_as_of':None,'retrieval_time_is_not_provider_snapshot_time':True,
            'position_market_value_sum':str(value) if value is not None else None,
            'broker_gross_position_value':number(gross) if gross is not None else None,
            'difference':str(value-Decimal(number(gross))) if value is not None and gross is not None else None,
            'qualifies_complete_portfolio_NAV':False,'available_funds_are_not_available_cash':True,
            'buying_power_is_not_funding_authorization':True,'trade_history_completeness_attested':False}
    return {'schema_version':'Family.W5.ReadonlyBrokerView.v1','client_id':request['client_id'],
        'run_id':request['run_id'],'owner':deepcopy(owner),'source_db_sha256':manifest['source_db_sha256'],
        'source_descriptor_digest':digest(source),'captured_at':manifest['captured_at'],
        'positions':rows,'cash':cash,'order_source':order_source,
        'owner_authorization':authorization,'database_written':False,'trade_action':'NO_TRADE',
        **({'positions_retrieved_at': positions_at} if positions_at is not None else {}),
        **({'complete_position_coverage': coverage} if coverage else {}),
        **({'reconciliation_quality':quality} if quality else {})}


def project_positions(original,view):
    if view is None:return deepcopy(original)
    by={p['source_instrument']['ticker']:p for p in original}
    if len(by)!=len(original):raise ValueError('BROKER_REGISTRY_SYMBOL_AMBIGUOUS')
    output=[]
    received_at = view.get('positions_retrieved_at', view['captured_at'])
    for row in view['positions']:
        if row['symbol'] not in by:raise ValueError('BROKER_NEW_ASSET_MAPPING_REQUIRED:'+row['symbol'])
        old=by[row['symbol']];p=deepcopy(old);instrument=p['source_instrument']
        if instrument.get('quote_currency') not in (None,row['currency']):
            raise ValueError('BROKER_REGISTRY_CURRENCY_CONFLICT')
        p['original_db_position']=deepcopy(old)
        instrument.update(quote_currency=row['currency'],broker_contract_id=row['contract_id'],
            identity_overlay_scope='OWNER_BOUND_BROKER_CONTRACT_AND_CURRENCY__EXCHANGE_UNCHANGED')
        source_row={'source_reference':'IBKR:CONID:'+str(row['contract_id']),
            'account_key':view['owner']['account'],'broker_position':deepcopy(row['raw_broker_position'])}
        p.update(quantity=row['quantity'],quantity_state='KNOWN',source_position={
            'client_id':view['client_id'],'account_key':view['owner']['account'],
            'instrument_key':p['instrument_key'],'quantity_decimal':row['quantity'],
            'as_of_utc':received_at,'received_at_utc':received_at,
            'source_kind':'BROKER_READONLY_SNAPSHOT','source_row':source_row,
            'source_db_sha256':view['source_db_sha256'],
            'broker_source_descriptor_digest':view['source_descriptor_digest']})
        p['source_fields']={name:[{'value_state':'KNOWN','currency_code':row['currency'],
            'unit':row['currency']+'_PER_SHARE','value':row[field],
            'source_reference':source_row['source_reference']}] for name,field in
            [('last_price_displayed','market_price'),('average_price_displayed','average_price')]}
        output.append(p)
    return output


def _omitted_position_evidence(original, owner, coverage, symbol):
    """Locate the owner-bound instrument and check complete position coverage."""
    matches = [p for p in original if p['source_instrument'].get('ticker') == symbol]
    if len(matches) != 1 or matches[0]['source_position'].get('account_key') != owner['account']:
        return None, False
    old = matches[0]
    source = old['source_position']
    confirmed = (coverage is not None and old['source_instrument'].get('quote_currency') == owner['currency']
                 and source.get('as_of_utc') is not None
                 and time(source['as_of_utc']) <= time(coverage['as_of']))
    return old, confirmed


def project_omitted_analysis_position(original, view, symbol):
    """Keep the selected registered holding on a read-only report if the broker omits it."""
    coverage = view.get('complete_position_coverage')
    old, confirmed = _omitted_position_evidence(original, view['owner'], coverage, symbol)
    if old is None:
        return None
    account = view['owner']['account']
    reason = ('COMPLETE_CURRENT_ACCOUNT_OPEN_POSITIONS_ABSENCE' if confirmed
              else 'CURRENT_BROKER_POSITION_OMITTED_PENDING')
    quantity = '0' if confirmed else None
    row = deepcopy(old)
    row.update(quantity=quantity, quantity_state='KNOWN' if confirmed else 'UNKNOWN',
        original_db_position=deepcopy(old), source_fields={}, source_position={
            'client_id': view['client_id'], 'account_key': account,
            'instrument_key': old['instrument_key'], 'quantity_decimal': quantity,
            'as_of_utc': coverage['as_of'] if confirmed else None,
            'received_at_utc': view.get('positions_retrieved_at'),
            'source_kind': 'BROKER_READONLY_SNAPSHOT',
            'source_row': {'source_reference': reason, 'account_key': account,
                           'position_coverage': deepcopy(coverage)},
            'source_db_sha256': view['source_db_sha256'],
            'broker_source_descriptor_digest': view['source_descriptor_digest']})
    return row


def project_holdings(holdings,positions,view):
    if view is None:return deepcopy(holdings)
    out=deepcopy(holdings)
    old={digest(p['original_db_position']['source_position']['source_row']) for p in positions}
    out['analysis_security_positions']=[r for r in out['analysis_security_positions'] if digest(r['source_row']) not in old]
    for p in positions:
        source=p['source_position']
        out['analysis_security_positions'].append({'symbol':p['source_instrument']['ticker'],
            'instrument':deepcopy(p['source_instrument']),'quantity':p['quantity'],'quantity_state':p['quantity_state'],
            'currency':view['owner']['currency'],'broker_label':'IB','source_kind':'BROKER_READONLY_SNAPSHOT',
            'source_row':deepcopy(source['source_row']),'source_run_id':view['run_id'],
            'observed_at':source['as_of_utc'],'received_at':source['received_at_utc'],
            'source_fields':deepcopy(p['source_fields'])})
    out['broker_snapshot_source_digest']=view['source_descriptor_digest']
    return out
