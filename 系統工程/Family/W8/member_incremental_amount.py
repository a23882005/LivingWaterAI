"""Per-instrument zero decisions from a verified constraint on new money."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from hashlib import sha256
from zoneinfo import ZoneInfo
from member_market_source import read_json, time
from family_input import digest


def _bond_work3(source, report, request, target_lines, root):
    from v75_runtime.models import V75RunInput
    from v75_runtime.work3 import build_work3_state
    proof = read_json(source)
    current = report['current_portfolio_reference']
    snapshot = request['client_snapshot']['payload']
    if (proof['source_db_sha256'] != snapshot['source_sha256'] or proof['owner']['client_id'] != request['client_id']
            or proof['trade_authorization'] != 'NONE' or time(proof['evaluation_at']) > time(request['evaluation_at'])):
        raise PermissionError('BOND_ACCOUNT_SOURCE_MISMATCH')
    data = deepcopy(proof['native_input'])
    owner = proof['owner']
    if (data['broker_account_id'] != owner['account'] or data['currency'] != owner['currency']
            or data['client_ref'] != owner['client_id'] or data['broker_domain_type'] != owner['funding_domain']):
        raise PermissionError('BOND_DOMAIN_SOURCE_MISMATCH')
    quotes = current['contract']['registered_position_observations']
    if any(not quotes.get(pos['asset_id']) for pos in data['existing_bond_holdings']):
        return {}, None
    registered = proof['registered_positions']
    # Rebind only the same W1 account and its approved targets, retaining other accounts separately.
    for pos in data['existing_bond_holdings']:
        symbol = pos['asset_id']
        fact = registered[symbol]
        match = [r for r in snapshot['tables']['portfolio_position'] if
                 r['account_key'] == owner['account'] and r['instrument_key'] == fact['instrument_key']]
        if (fact['account_key'] != owner['account'] or pos['broker_account_id'] != owner['account']
                or not match or fact['source_row'] not in match
                or max(r['as_of_utc'] for r in match) != fact['source_row']['as_of_utc']
                or quotes[symbol]['market_identity']['currency'] != owner['currency']):
            raise PermissionError('BOND_EXISTING_SOURCE_OR_CURRENCY')
        pos['amount']['amount'] = str(Decimal(fact['source_row']['quantity_decimal']) * Decimal(quotes[symbol]['observed_close']))
    for line in data['target_bond_holdings']:
        symbol = line['asset_id']
        target = target_lines.get(symbol, {})
        if (line['broker_account_id'] != owner['account'] or target.get('value_state') != 'KNOWN'
                or target['currency'] != owner['currency'] or symbol not in data['authorized_universe']
                or symbol not in proof['original_twd_targets']):
            raise PermissionError('BOND_APPROVED_ACCOUNT_TARGET_REQUIRED')
        line['target_amount']['amount'] = target['amount']
    data.update(run_id=request['run_id'], analysis_timestamp=request['evaluation_at'])
    from menu04_account_approval import sgov_reference
    approval = sgov_reference(report.get('approved_account_planning'), request, owner,
                              data['target_bond_holdings'], allow_converted_usd=True)
    state = build_work3_state(V75RunInput.model_validate(data),
                              approved_sgov_target_ref=approval).model_dump(mode='json')
    if isinstance(owner.get('broker'), str) and owner['broker'].strip():
        state['funding_owner_binding'] = {
            'owner': deepcopy(owner), 'run_id': request['run_id'],
            'evaluation_at': request['evaluation_at'], 'source_db_sha256': snapshot['source_sha256'],
        }
    reasons = {}
    for item in state['eligibility_assessments']:
        if (item['eligibility_state'] == 'INELIGIBLE_NEW_ALLOCATION' and 'NON_CORE_NOT_AUTHORIZED' in item['reason_codes']
                and item['asset_id'] not in target_lines):
            reasons[item['asset_id']] = 'V75_EXISTING_HOLDING_OUTSIDE_AUTHORIZED_UNIVERSE'
    for gap in state['gap_calculations']:
        rem = gap['remaining_target_gap_amount']
        if (rem['status'] == 'KNOWN' and Decimal(rem['value']['amount']) == 0
                and gap['eligibility_state'] == 'ELIGIBLE'
                and ('SAME_ACCOUNT_EXISTING_HOLDINGS_ONLY' in gap['reason_codes']
                     or (approval is not None and 'SGOV_GAP_USES_BOND_BUCKET_ONLY' in gap['reason_codes']))):
            reasons[gap['asset_id']] = 'V75_SAME_ACCOUNT_REMAINING_GAP_ZERO'
    return reasons, state


def _existing_only_bond(symbol, positions, market):
    from v75_runtime.enums import BrokerDomainType
    from v75_runtime.work3 import EXISTING_MANAGEMENT_ONLY, _classify_asset
    if symbol not in EXISTING_MANAGEMENT_ONLY or market['market_identity']['currency'] != 'USD':
        return None
    if not positions or any(p.get('issue') or p.get('quantity') is None for p in positions):
        return None
    value = sum(Decimal(p['quantity']) for p in positions) * Decimal(market['observed_close'])
    if value <= 0:
        return None
    domains = (BrokerDomainType.US_BROKER, BrokerDomainType.TW_SUB_BROKERAGE)
    for domain in domains:
        for authorized in (True, False):
            result = _classify_asset(symbol, authorized=authorized, existing_amount=value, broker_domain_type=domain)
            if (result.new_long_term_target_allowed or not result.existing_position_management_allowed
                    or 'REMOVED_FROM_GENERIC_NEW_ALLOCATION' not in result.reason_codes):
                return None
    return 'V75_EXISTING_ONLY_NO_NEW_BUY'


def _zero_for_base_and_left(row, quote, stages, config, request, root, deploy):
    from approved_v04_technical import load_profile
    from member_market_source import read_market
    if not stages or any(Decimal(stages[s]) > 0 for s in {'STAGE_1', *deploy.LEFT_STAGES}):
        return None
    sym = row['symbol']
    ref = config.get('independent_technical_histories', {}).get(sym)
    primary = config.get('market_sources', {}).get(sym, {})
    if not ref or primary.get('provider') != 'MASSIVE_RAW_DAILY' or ref.get('provider') != 'YAHOO_CHART':
        return None
    m = row.get('market') or {}
    binding = (row.get('formal_conclusion') or {}).get('binding', {})
    if (binding.get('run_id') != request['run_id'] or binding.get('client_id') != request['client_id']
            or binding.get('source_db_sha256') != request['client_snapshot']['payload']['source_sha256']
            or primary.get('sha256') != m.get('source_sha256') or primary.get('sha256') == ref.get('sha256')):
        return None
    profile = load_profile(Path(__file__).with_name('owner_approved_v10.json'))
    try:
        second = read_market(ref, symbol=sym, evaluation_at=request['evaluation_at'], repo_root=root,
                            profile=profile, is_etf=m['market_identity']['provider_type']=='ETF')
    except (OSError, ValueError, KeyError, ArithmeticError) as error:
        row['independent_stage_check_issue'] = str(error)
        return None
    if not second or m['observed_date'] != second['observed_date'] or m['observed_date'] != quote['observed_date']:
        return None
    if (m['market_identity']['currency'] != quote['market_identity']['currency']
            or abs(Decimal(str(m['observed_close'])) - Decimal(quote['observed_close'])) > Decimal('0.01')):
        return None
    for item in (m, second):
        flags = item.get('v82_original_aggregation', {})
        if (item.get('observed_date') != item.get('latest_expected_completed_session')
                or flags.get('right_confirmation') != 'FALSE' or flags.get('runaway_up') != 'FALSE'
                or item.get('history_quality', {}).get('invalid_source_rows')
                or (item.get('approved_technical') or {}).get('approval_status') != 'APPROVED_FOR_IMPLEMENTATION'):
            return None
    if (m['market_identity']['currency'] != second['market_identity']['currency']
            or m['market_identity']['exchange'] != second['market_identity']['exchange']
            or abs(Decimal(str(m['observed_close'])) - Decimal(str(second['observed_close']))) > Decimal('0.01')):
        return None
    return {'allowed_stage_gaps': {s: stages[s] for s in sorted({'STAGE_1', *deploy.LEFT_STAGES})},
            'observed_session': m['observed_date'], 'rule_sha256': m['approved_technical']['spec_sha256'],
            'provider_sha256': [m['source_sha256'], second['source_sha256']],
            'right_confirmation': 'FALSE', 'runaway_up':'FALSE'}

def calculate(report, request, config, root):
    # The live entry rebuilds Work3 from the configured source on every run.
    report.pop('incremental_bond_work3', None)
    portfolio = report.get('current_portfolio_reference') or {}
    contract = portfolio.get('contract', {})
    if 'registered_position_observations' not in contract:
        return
    facts = report.get('accepted_owner_financial_facts') or {}
    target_lines = {}
    multiple_buckets = set()
    for line in request['confirmed_target']['payload']['draft']['target_lines']:
        sym = line.get('ticker')
        if sym:
            if sym in target_lines:
                multiple_buckets.add(sym)
            target_lines[sym] = line['target_amount']
    for sym in multiple_buckets:
        # Multiple designated buckets require separate attribution before sizing.
        target_lines[sym] = {'value_state': 'MULTIPLE_BUCKETS'}
    scope = config.get('settlement_restriction')
    restricted = set()
    if scope:
        source = Path(scope['local_path']).read_bytes()
        if (sha256(source).hexdigest() != scope['sha256'] or scope['source_quote'] not in source.decode('utf-8-sig')
                or scope['member'] != contract['member'] or scope['client_id'] != request['client_id']
                or scope['source_db_sha256'] != portfolio['source_db_sha256'] or scope['target_version'] != contract['target_version']
                or scope['applicable_date'] != time(request['evaluation_at']).astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()
                or scope['accepted_cash'] != facts['accepted_net_available_by_currency']):
            raise PermissionError('SETTLEMENT_RESTRICTION_SCOPE')
        restricted = {c for c in scope['unavailable_buy_currencies'] if Decimal(scope['accepted_cash'][c]) == 0}
    bond_reasons = {}
    if config.get('registered_bond_account_scope'):
        bond_reasons, state = _bond_work3(config['registered_bond_account_scope'],report,request,target_lines,root)
        if state is not None:
            report['incremental_bond_work3'] = state
    from member_stock_capacity import stock_capacity
    expected = report['positions'] + report['all_asset_coverage']['bonds']
    closes = contract['registered_position_observations']
    capacity_proof = None
    if all(closes.get(row['symbol']) for row in expected):
        capacity_proof = stock_capacity(root, request, report, config.get('registered_household_stock_scope'))
    return calculate_from_verified_inputs(report, request, config, root, target_lines, restricted,
                                          bond_reasons, capacity_proof)


def _reconciled_bond_claims(report, request, bond_symbols):
    from member_funding_summary import funding_round_binding

    funding = report.get('member_funding_summary') or {}
    if (report.get('formal_deployment_ready') is not True
            or funding.get('conserved') is not True or funding.get('status') != 'RECONCILED'
            or funding.get('issues') or funding.get('unresolved_assets')):
        return {}
    if (any(funding.get(key) != request[key] for key in ('client_id', 'run_id'))
            or ('round_binding' in funding and funding['round_binding'] != funding_round_binding(request))):
        raise PermissionError('BOND_PLAN_FUNDING_BINDING_MISMATCH')

    claims_by_symbol = defaultdict(list)
    for account in funding['accounts']:
        owner = account['owner']
        for claim in account['native_claims']:
            if claim['source_engine'] != 'V75' or claim['asset_id'] not in bond_symbols:
                continue
            if (claim['owner'] != owner or owner.get('client_id') != request['client_id']
                    or claim['run_id'] != request['run_id'] or claim['asset_class'] != 'BOND'
                    or not claim.get('native_decision_digest')):
                raise PermissionError('BOND_PLAN_FUNDING_BINDING_MISMATCH')
            claims_by_symbol[claim['asset_id']].append(claim)
    return claims_by_symbol



def _current_buy_pause(row, request, quote):
    pause = row.get('normal_buy_pause')
    gap = row.get('same_run_gap_price') or {}
    if (not pause or not quote or any(gap.get(key) != request[key] for key in ('client_id', 'run_id', 'evaluation_at'))
            or pause.get('position_valuation_source_sha256') != quote['source_sha256']
            or pause.get('session') != quote['observed_date']
            or quote['observed_date'] != quote.get('latest_expected_completed_session')
            or pause.get('amount') != {'currency': quote['market_identity']['currency'], 'amount': '0'}):
        return None
    from member_v82_analysis import normal_buy_pause
    return pause if pause == normal_buy_pause(row) else None


def _original_amount(row, report, request, pause, scoped):
    """Restore amounts from upstream decisions before applying 04 sizing again."""
    from member_funding_summary import same_financial_scope

    if pause:
        return deepcopy(pause['amount']), pause['quantity']
    financial = row.get('financial_chain') or {}
    if (not (report.get('member_funding_summary') or {}).get('issues')
            and financial.get('formal_deployment_ready') is True
            and same_financial_scope(financial, request, row['symbol'])):
        return deepcopy(financial['canonical_amount']), None
    if scoped:
        return deepcopy(scoped['final_amount']), scoped['final_quantity']
    return None, None


def calculate_from_verified_inputs(report, request, config, root, target_lines, restricted,
                                   bond_reasons, capacity_proof):
    """Size verified 04 inputs. The same step supports replay of a frozen private calculation."""
    from formal_mode_analysis import native
    deploy, _, _ = native(root)
    portfolio = report['current_portfolio_reference']
    contract = portfolio['contract']
    closed = contract['registered_position_observations']
    equity = {row['symbol'] for row in report['positions']}
    orders = (report.get('accepted_owner_financial_facts') or {}).get('buy_order_confirmation') or {}
    current = report.get('current_owner_business_facts') or {}
    groups = defaultdict(list)
    for item in portfolio['positions']:
        groups[item['symbol']].append(item)
    stock_ceiling_exhausted = False
    report.pop('household_stock_capacity', None)
    if capacity_proof:
        capacity = capacity_proof['capacity']
        report['household_stock_capacity'] = capacity_proof
        stock_ceiling_exhausted = (capacity['value_state'] == 'KNOWN'
                                   and Decimal(capacity['incremental_room']) == 0
                                   and Decimal(capacity['incremental_capacity']) == 0)
    from member_bond_decision_receipt import allocations
    from member_funding_summary import same_financial_scope
    from member_v82_advice import zero_estimate
    direct, bounds = allocations(report, request, config)
    bond_rows = {b['symbol']: b for b in report['all_asset_coverage']['bonds']}
    direct = [item for item in direct if item['symbol'] in bond_rows and closed.get(item['symbol'])]
    bounds = [item for item in bounds if item['symbol'] in bond_rows and closed.get(item['symbol'])]
    report.pop('direct_bond_allocations', None)
    reconciled_bonds = _reconciled_bond_claims(report, request, bond_rows)
    direct_by_symbol = defaultdict(list)
    bounds_by_symbol = defaultdict(list)
    for item in direct:
        direct_by_symbol[item['symbol']].append(item)
    for item in bounds:
        bounds_by_symbol[item['symbol']].append(item)
    if direct:
        report['direct_bond_allocations'] = direct
    results = []
    for row in report['positions'] + report['all_asset_coverage']['bonds']:
        symbol = row['symbol']
        quote = closed.get(symbol)
        pause = _current_buy_pause(row, request, quote)
        scoped_source = row.get('owner_scoped_financial_result') or {}
        scoped_complete = scoped_source.get('status') == 'SCOPED_FINANCIAL_COMPLETE_NO_NEW_BUY'
        scoped = None
        if (scoped_complete and quote and same_financial_scope(scoped_source, request, symbol)
                and scoped_source.get('final_amount') == {'currency': quote['market_identity']['currency'], 'amount': '0'}
                and scoped_source.get('final_quantity') == '0'):
            scoped = scoped_source
        previous_reason = row.pop('incremental_amount_reason', None)
        if (previous_reason is not None or row.get('financial_chain') is not None
                or row.get('normal_buy_pause') or scoped_complete):
            original_amount, original_quantity = _original_amount(row, report, request, pause, scoped)
            row.update(proposed_amount=original_amount, proposed_quantity=original_quantity)
        advice = row.get('allocation_advice')
        if advice and (row.get('normal_buy_pause') or scoped_complete):
            conclusion = row.get('formal_conclusion') or {}
            stage = scoped['selected_stage'] if scoped else conclusion.get('formal_stage')
            advice['selected_stage'] = stage
            if not advice.get('position_reference_issue'):
                advice['selected_estimate'] = zero_estimate(conclusion, pause=pause, scoped=scoped) or next(
                    (scenario for scenario in advice['scenarios'] if scenario['stage'] == stage), None)
        for field, current_receipts in (('direct_bond_allocations', direct_by_symbol),
                                        ('direct_bond_upper_bounds', bounds_by_symbol)):
            row.pop(field, None)
            if symbol in current_receipts:
                row[field] = current_receipts[symbol]
        row.pop('reachable_stage_gap_proof', None)
        row.pop('independent_stage_check_issue', None)
        row.pop('sec_eps_reference', None)
        if not quote:
            market = row.get('market') or {}
            identity = market.get('market_identity') or {}
            missing = contract.get('missing_registered_closes', {}).get(symbol, {})
            expected = contract.get('expected_current_quotes', {}).get(symbol, {})
            row.update(proposed_amount=None, proposed_quantity=None,
                       incremental_amount_reason='MISSING_REGISTERED_CLOSE')
            advice = row.get('allocation_advice')
            if advice:
                advice.update(price=None, price_date=None, scenarios=[], selected_estimate=None)
                advice['missing_estimate_inputs'] = sorted(set(advice.get('missing_estimate_inputs', [])) | {'observed_price'})
            row['result_digest'] = digest({k:v for k,v in row.items() if k != 'result_digest'})
            results.append({'symbol': symbol, 'amount': None, 'reason': 'MISSING_REGISTERED_CLOSE',
                            'currency': missing.get('currency') or expected.get('currency') or identity.get('currency'),
                            'exchange': identity.get('exchange') or missing.get('exchange'),
                            'expected_market_date': missing.get('session_date') or market.get('latest_expected_completed_session') or expected.get('session_date'),
                            'market_date': None, 'source_sha256': None, 'stage_gaps_TWD': {}})
            continue
        currency = quote['market_identity']['currency']
        eps_sources = config.get('stock_eps_reference_sources', {}).get(symbol)
        if eps_sources is not None and symbol not in bond_rows:
            from member_sec_eps_reference import build as build_eps_reference
            market = row.get('market') or {}
            identity = quote['market_identity']
            if not {'exchange', 'provider_symbol'} <= identity.keys() and market.get('observed_date') == quote['observed_date']:
                identity = {**market['market_identity'], **identity}
            try:
                row['sec_eps_reference'] = build_eps_reference(
                    eps_sources, symbol, {**quote, 'market_identity': identity}, request)
            except FileNotFoundError:
                row['sec_eps_reference'] = {'status': 'REGISTERED_SEC_FILE_MISSING'}
        reason = bond_reasons.get(symbol)
        from current_market_contract import new_buy_scope
        scope_decision = row.get('new_buy_scope') or new_buy_scope(contract, symbol, request=request) or {}
        retired = scope_decision.get('reason') == 'RETIRED_VALU_SHARE_CLASS_LISTING'
        if (scope_decision.get('additional_buy_authorized') is False and scope_decision.get('run_id') == request['run_id']
                and scope_decision.get('symbol') == symbol and (retired or symbol not in target_lines)):
            reason = 'NO_AUTHORIZED_ADDITIONAL_BUY'
        if currency in restricted:
            reason = 'NO_AUTHORIZED_SETTLEMENT_ROUTE'
        stages = {}
        pos = groups[symbol]
        target = target_lines.get(symbol) or {}
        if symbol not in equity and reason is None:
            reason = _existing_only_bond(symbol, pos, quote)
        bounded_stage_proof = None
        if (not retired and symbol in equity and target.get('value_state') == 'KNOWN' and target.get('currency') == 'TWD'
                and portfolio.get('formal_NAV_source_qualified') is True and pos
                and not any(i.get('issue') or i.get('quantity') is None for i in pos)
                and orders.get('no_unfilled_buy_orders') is True and current.get('no_open_buy_orders') is True):
            qty = sum(Decimal(i['quantity']) for i in pos)
            fx = Decimal(1) if currency == 'TWD' else Decimal(portfolio['reporting_FX']['quote_per_base'])
            price = Decimal(quote['observed_close']) * fx
            for stage, pct in deploy.STAGE_RATE_PCT.items():
                gap = deploy.calculate_position_gap(project_target_position_amount=target['amount'],target_rate=pct/100,
                        confirmed_position_qty=qty,canonical_valuation_price=price,active_orders=[])
                stages[stage] = str(gap.positive_deployment_gap)
            if stages and all(Decimal(v) == 0 for v in stages.values()):
                reason = 'V82_ALL_APPROVED_STAGES_HAVE_ZERO_GAP'
            elif reason is None and report.get('planning_ledger_resource', {}).get('cycle_count') == 0:
                bounded_stage_proof = _zero_for_base_and_left(row, quote, stages, config, request, root, deploy)
                if bounded_stage_proof:
                    reason = 'V82_ALL_REACHABLE_STAGE_GAPS_ZERO'
        if not reason and symbol in equity and stock_ceiling_exhausted:
            reason = 'HOUSEHOLD_STOCK_CEILING_EXHAUSTED'
        amount = row.get('proposed_amount')
        previous_ceiling_only = previous_reason in ('HOUSEHOLD_STOCK_CEILING_EXHAUSTED',
                                                  'HOUSEHOLD_STOCK_CAPACITY_RECHECK_REQUIRED')
        if reason is None and amount is None and previous_ceiling_only:
            row['incremental_amount_reason'] = 'HOUSEHOLD_STOCK_CAPACITY_RECHECK_REQUIRED'
        if reason is None and pause:
            reason = 'V82_NORMAL_NEW_BUYS_PAUSED'
        if reason is None and scoped and scoped['final_amount'] == amount:
            reason = scoped['known_zero_basis']
        if reason:
            if amount is not None and (Decimal(amount['amount']) != 0 or amount['currency'] != currency):
                raise ValueError('NEW_AMOUNT_CONFLICT_WITH_ORIGINAL_DECISION')
            amount = {'currency':currency,'amount':'0'}
            row.update(proposed_amount=amount, proposed_quantity='0', incremental_amount_reason=reason)
            if bounded_stage_proof:
                row['reachable_stage_gap_proof'] = bounded_stage_proof
        if symbol in reconciled_bonds:
            from funding_guard import amount as exact_amount
            claims = reconciled_bonds[symbol]
            if all(claim['owner']['currency'] == currency for claim in claims):
                direct_use = sum((exact_amount(claim['amount']) for claim in claims), Decimal(0))
                restricted_buy = reason is not None or scope_decision.get('additional_buy_authorized') is False
                if direct_use > 0 and restricted_buy:
                    raise ValueError('RECONCILED_BOND_PLAN_CONFLICTS_WITH_BUY_RESTRICTION')
                if not restricted_buy:
                    if amount is not None and (amount['currency'] != currency or exact_amount(amount['amount']) != direct_use):
                        raise ValueError('RECONCILED_BOND_PLAN_CONFLICTS_WITH_ASSET_AMOUNT')
                    amount = {'currency': currency, 'amount': str(direct_use)}
                    reason = 'V75_RECONCILED_DIRECT_BOND_PLAN'
                    row.update(proposed_amount=amount, incremental_amount_reason=reason)
        row['result_digest'] = digest({k:v for k,v in row.items() if k != 'result_digest'})
        if amount is None and row.get('incremental_amount_reason') == 'HOUSEHOLD_STOCK_CAPACITY_RECHECK_REQUIRED':
            reason = 'HOUSEHOLD_STOCK_CAPACITY_RECHECK_REQUIRED'
        entry = {'symbol':symbol,'amount':amount,'reason':reason,'market_date':quote['observed_date'],
                 'currency':currency,'stage_gaps_TWD':stages,'source_sha256':quote['source_sha256']}
        if amount is None:
            upstream = [item for item in row.get('missing_inputs', []) if isinstance(item, dict) and item.get('field')]
            entry['missing_inputs'] = {
                'stage_required_unknown_fields': list((row.get('formal_conclusion') or {}).get('stage_required_unknown_fields') or []),
                'upstream_fields': [{k:item[k] for k in ('field', 'reason', 'producer', 'responsibility') if k in item}
                                    for item in upstream],
            }
        results.append(entry)
    report['incremental_amounts'] = results
    if 'allocation_advice' in report:
        report['allocation_advice']['assets_calculated'] = sum(
            bool((row.get('allocation_advice') or {}).get('scenarios')) for row in report['positions'])
    report.pop('incremental_funding_reconciliation', None)
    # The aggregate coverage owns the original bond-row digests.
    coverage=report['all_asset_coverage']
    coverage['coverage_digest']=digest({k:v for k,v in coverage.items() if k!='coverage_digest'})
    from member_incremental_funding import build as reconcile_incremental_funding
    from member_first_cycle_budget import registered_sources
    reconciliation = reconcile_incremental_funding(report, request, bond_sources=config.get('member_bond_funding_evidence'),
        stock_sources=registered_sources(config,report),
        ibkr_fractional_source=config.get('ibkr_fractional_reference'),
        registered_work6_sources=config.get('ibkr_work6_receipt_sources'))
    if reconciliation is not None:
        report['incremental_funding_reconciliation'] = reconciliation
