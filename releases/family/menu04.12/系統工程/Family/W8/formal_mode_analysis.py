"""Source-bound Base/Left/Right/Trend analysis using the original V82 functions.

This view does not invoke funding Work4, create an order, or pretend unresolved
Stage/FX/orders are zero. Canonical deployment and Work9 remain independent.
"""
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
import sys
from approved_v04_technical import both,either,truth
from family_input import digest


def tri(value):
    if value is True or value=='TRUE':return True
    if value is False or value=='FALSE':return False
    return None


def neg(value):return None if value is None else not value


def native(root):
    path=Path(root)/'系統工程/股票V80/正式Runtime/v82_runtime_greenfield/src'
    if str(path) not in sys.path:sys.path.insert(0,str(path))
    import livingwater_v82_runtime as runtime
    if Path(runtime.__file__).resolve().parent!=path/'livingwater_v82_runtime':
        raise PermissionError('FORMAL_MODE_RUNTIME_SOURCE_MISMATCH')
    from livingwater_v82_runtime import deployment as dep
    from livingwater_v82_runtime.enums import PredicateTruth,NormalDeploymentMode
    return dep,PredicateTruth,NormalDeploymentMode


def resolve_mode_context(root,*,up,right,left_price_conditions,fundamentals_viable,left_safety,
                         stage_facts,left_stage=None,trend_stage=None):
    dep,P,M=native(root)
    price=either(*(left_price_conditions.values())) if left_price_conditions else None
    left=both(price,fundamentals_viable,left_safety)
    mode=dep.select_deployment_mode(runaway_up=P(truth(up)),right_add=P(truth(right)),left_buy_point=P(truth(left)))
    stage=dep.resolve_deployment_stage(mode=mode,left_stage=left_stage,trend_stage=trend_stage)
    required={'asset_identity','primary_framework','fundamentals_viable','valuation_legal'}
    unknown=sorted(required-set(stage_facts))
    unknown+=sorted(k for k,v in stage_facts.items() if v is None)
    blocked=sorted(k for k,v in stage_facts.items() if v is False)
    stage_ready=not unknown and not blocked and stage.stage!='UNKNOWN'
    return {'market_predicates':{'runaway_up':truth(up),'right':truth(right),'left':truth(left)},
        'left_inputs':{'price_condition_at_least_one':truth(price),
            'price_conditions':{k:truth(v) for k,v in left_price_conditions.items()},
            'fundamentals_long_term_viable':truth(fundamentals_viable),'left_safety_negations_absent':truth(left_safety)},
        'four_modes':{'Base':{'selection_predicate':truth(both(neg(up),neg(right),neg(left))),
                'technical_confirmation_required':False,'reference_stage':'STAGE_1'},
            'Left':{'market_predicate':truth(left),'reference_stages':['STAGE_'+str(i) for i in range(2,8)],
                'oversold_required_for_entry':False},
            'Right':{'market_predicate':truth(right),'reference_stage':'STAGE_8'},
            'Trend':{'market_predicate':truth(up),'reference_stage_maximum':'STAGE_9'}},
        'selected_mode':mode.value,'native_stage_result':{
            'mode':stage.mode.value,'stage':stage.stage,'target_rate':str(stage.target_rate) if stage.target_rate is not None else None,
            'reason_codes':list(stage.reason_codes)},
        'formal_stage':stage.stage if stage_ready else 'UNKNOWN',
        'canonical_target_rate':str(stage.target_rate) if stage_ready else None,
        'stage_required_unknown_fields':unknown,'stage_disallowed_fields':blocked,
        'call_trace':['V82.select_deployment_mode','V82.resolve_deployment_stage']}


def target_for_symbol(request,symbol,*,projection=None):
    lines=request.get('confirmed_target',{}).get('payload',{}).get('draft',{}).get('target_lines',[])
    found=[r for r in lines if r.get('ticker')==symbol]
    if not found and projection and symbol in projection.get('targets',{}):
        return deepcopy(projection['targets'][symbol]['target_amount'])
    if len(found)!=1:
        return {'value_state':'UNKNOWN','amount':None,'currency':None,
            'reason':'NO_UNIQUE_TARGET_FOR_THIS_SYMBOL_IN_CURRENT_APPROVED_ALLOCATION',
            'absence_is_not_zero':True}
    return deepcopy(found[0]['target_amount'])


def valuation_currency(request,market):
    # Position-gap arithmetic compares the target's money unit with the
    # canonical quote's unit. An all-account request has no selected currency;
    # that absence must not create a conversion between identical currencies.
    return (market.get('market_identity') or {}).get('currency') or request['owner'].get('currency')


def order_source(request,confirmation=None,*,broker_orders=None,buy_confirmation=None):
    from owner_financial_confirmation import bind_buy_orders
    result=bind_buy_orders(_original_order_source(request,confirmation,broker_orders=broker_orders),
        buy_confirmation,request)
    if result.get('status')=='VERIFIED' and (result.get('source') or {}).get('current_owner_business_fact'):
        result.update(active_sell_orders=[],sell_orders_confirmed_empty=True)
    return result


def _original_order_source(request,confirmation=None,*,broker_orders=None):
    if broker_orders is not None:
        if (broker_orders.get('schema_version')!='Family.W5.BrokerOrderExposure.v1'
            or broker_orders.get('client_id')!=request['client_id']
            or broker_orders.get('owner')!=request['owner'] or broker_orders.get('run_id')!=request['run_id']
            or broker_orders.get('source_db_sha256')!=request['client_snapshot']['payload']['source_sha256']
            or broker_orders.get('source_descriptor_digest')!=request.get('broker_snapshot_source_digest')):
            raise PermissionError('BROKER_ORDER_SOURCE_BINDING_MISMATCH')
        return deepcopy(broker_orders)
    if confirmation is not None:
        if (confirmation.get('schema_version')!='Family.W8.OwnerNoOpenOrders.v1'
            or confirmation.get('client_id')!=request.get('client_id')
            or confirmation.get('owner')!=request.get('owner')
            or confirmation.get('no_open_orders') is not True
            or not confirmation.get('source_reference')):
            raise PermissionError('OWNER_NO_OPEN_ORDERS_SCOPE_MISMATCH')
        return {'status':'VERIFIED','active_orders':[],
            'basis':'OWNER_EXPLICIT_NO_OPEN_ORDERS','source':deepcopy(confirmation),
            'run_id':request['run_id'],'source_db_sha256':request['client_snapshot']['payload']['source_sha256'],
            'historical_order_or_fill_completeness_asserted':False}

    tables=request['client_snapshot']['payload']['tables'];badge=[]
    for row in tables.get('portfolio_snapshot_item',[]):
        if row.get('entity_key')=='IB_SCREEN' and row.get('field_key')=='order_tab_count':
            badge.append(deepcopy(row))
    # A screenshot tab badge is not an order ledger. No default active_orders=[]
    # is admitted when the owner has supplied only holdings or a badge count.
    return {'status':'UNKNOWN','active_orders':None,'screenshot_badge_facts':badge,
        'reason':'ORDER_DIRECTION_REMAINING_QTY_STATE_AND_FILL_RECONCILIATION_NOT_IN_SOURCE',
        'required_fields':['asset_id','side','state','order_qty','confirmed_filled_qty','as_of','available_at'],
        'checked_sources':['official SQLite portfolio_snapshot_item','official SQLite table schema','approved Project source'],
        'holdings_acceptance_is_not_order_completeness':True}


def reference_orders_covered(orders, symbol):
    """A partial working-order snapshot can still cover unaffected instruments."""
    if orders.get('status') == 'VERIFIED' or orders.get('complete_for_open_order_exposure'):
        return True
    if orders.get('status') != 'BROKER_WORKING_EXPOSURE_PARTIAL':
        return False
    unresolved = orders.get('unresolved_order_symbols')
    return unresolved is not None and symbol not in unresolved


def native_orders(root, orders, symbol, *, reference_only=False):
    covered = (reference_orders_covered(orders, symbol) if reference_only
               else orders.get('complete_for_open_order_exposure'))
    if not covered:
        return ()
    dep,_,_=native(root)
    from livingwater_v82_runtime.enums import OrderLifecycleState
    return tuple(dep.ActiveOrderExposure(order_intent_id=o['order_intent_id'],side=o['side'],
        state=OrderLifecycleState(o['state']),order_qty=Decimal(o['order_qty']),
        confirmed_filled_qty=Decimal(o['confirmed_filled_qty']))
        for o in (orders.get('active_orders') or ()) if o['asset_id']==symbol)


def order_result_status(orders):
    if orders.get('buy_orders_confirmed_empty') and orders.get('status')=='OWNER_CONFIRMED_BUY_SIDE_ONLY':
        return 'OWNER_CONFIRMED_NO_UNFILLED_BUYS__SELL_SIDE_UNRESOLVED'
    if orders.get('complete_for_open_order_exposure'):
        return ('BROKER_WORKING_EXPOSURE_ACCOUNTED' if orders.get('lifecycle_fully_resolved')
            else 'BROKER_WORKING_EXPOSURE_ACCOUNTED__REPLACEMENT_LIFECYCLE_PENDING')
    return 'OWNER_CONFIRMED_NO_OPEN_ORDERS' if orders.get('status')=='VERIFIED' else 'PENDING_OWNER_ORDER_CONFIRMATION'


def event_coverage(request):
    raw=request.get('macro_snapshot',{}).get('payload',{})
    news=raw.get('news',[])
    return {'status':'NOT_VERIFIED','confirmed_no_active_event':None,'absence_asserted':False,
        'source_digest':request.get('macro_snapshot',{}).get('digest'),
        'source_path':request.get('macro_snapshot',{}).get('source_path'),
        'existing_news_rows':len(news) if isinstance(news,list) else None,
        'required_fields':['required_domain_coverage','event_registry_checkpoint','active_event_status','coverage_cutoff'],
        'reason':'NEWS_ROWS_ARE_NOT_A_VERIFIED_NEGATIVE_EVENT_SEARCH_OR_COMPLETE_ACTIVE_EVENT_REGISTRY'}


def left_entry_sources(row,request):
    """Bind source-owner Work41 assertions; never invent missing price rules."""
    from v82_core_source import left_inputs,LEFT_PRICE,LEFT_EVENT
    inputs=left_inputs(row['core_observation'].get('qualified_core_source'),request,row['symbol'])
    conditions={};audit={}
    definitions={
        'price_map_zone':'original asset-local map, bounds and first-Left eligibility',
        'near_confirmed_low':'approved asset-local proximity rule and confirmed pivot validity',
        'near_important_ma_or_support':'approved asset-local proximity rule and eligible support',
        'meaningful_drawdown':'approved asset-local reference high, basis, window and meaningful depth rule'}
    for name in LEFT_PRICE:
        record=inputs.get(name);conditions[name]=tri(record['value']) if record else None
        if record:
            original=record['original_assertion'];market=row['market']
            from v82_core_source import time
            identity=market.get('market_identity') or {}
            # One exact completed observation, not an alias, another listing,
            # another adjustment basis or a previous-session double shift.
            if (not market.get('source_sha256') or original.get('market_source_sha256')!=market['source_sha256']
                or not all(identity.get(k) for k in ('exchange','currency','provider_symbol'))
                or original.get('market_identity')!=identity
                or not market.get('completed_session_close_at')
                or time(original['session_close_at'])!=time(market['completed_session_close_at'])
                or original.get('price_basis')!=(market.get('history_quality') or {}).get('price_basis')):
                raise PermissionError('V82_LEFT_MARKET_IDENTITY_BASIS_OR_COMPLETED_SESSION_MISMATCH:'+name)
        audit[name]={'truth':truth(conditions[name]),
            'status':'BOUND_ORIGINAL_SOURCE' if record and conditions[name] is not None else
                'SOURCE_GAP' if record or name=='price_map_zone' else 'SPEC_GAP',
            'required_definition':definitions[name],
            'source_gap':record is None or conditions[name] is None,
            'source_leaf':deepcopy(record),'rule_reference':'V82 Work41-A',
            'no_default_threshold_or_stage_mapping':True}
    coverage=event_coverage(request);record=inputs.get(LEFT_EVENT);event_clear=None
    if record:
        from livingwater_v82_runtime.approved_profiles import event_recheck
        original=record['original_assertion']
        recheck=event_recheck(original['event_dependencies'],
            dependency_scope_verified=original['event_dependency_scope_verified'])
        event_clear=both(tri(record['value']),tri(recheck.value))
        coverage.update(status='BOUND_ORIGINAL_EVENT_SOURCE',
            confirmed_no_uncontrollable_event_gap=truth(event_clear),
            original_event_source=deepcopy(record),event_recheck_truth=recheck.value,
            reason='ORIGINAL_ASSERTION_AND_WORK34_DEPENDENT_EVENT_RECHECK__NOT_NEWS_ABSENCE')
        # An explicit uncontrolled-gap veto cannot coexist with a clear Core
        # Hard Gate. Return a source conflict rather than a usable permission.
        if tri(record['value']) is False and row['core_observation']['result']['permission']['hard_gate']=='NOT_TRIGGERED':
            raise PermissionError('V82_LEFT_EVENT_VETO_CORE_GATE_CONFLICT')
    audit[LEFT_EVENT]={'truth':truth(event_clear),
        'status':'BOUND_ORIGINAL_SOURCE' if record else 'SOURCE_GAP',
        'required_source':'explicit gap-risk assertion, complete domain/active registry checkpoint and dependent Work34 rechecks',
        'source_leaf':deepcopy(record),'absence_inferred_from_news':False}
    return conditions,event_clear,coverage,audit


def build_formal_conclusion(root,row,request,*,target_projection=None,approved_source_descriptor=None):
    dep,P,M=native(root);core=row['core_observation']['result'];market=row['market'];approved=market.get('approved_technical',{})
    technical=core['technical'];up=tri(technical['runaway_up']);right_technical=tri(technical['right_confirmation']);down=tri(technical['runaway_down'])
    valuation=core['valuation'];legal=True if valuation['formal_output_eligible'] else None
    value_level=valuation['level'];value_zone=(value_level in ('CHEAP','NORMAL')) if legal else None
    # Required ETF structural facts are distinct from the company-thesis score
    # and the sign of aggregate earnings growth. The source facts are absent.
    from owner_qqq_scope import read as read_owner_rule
    owner_rule=read_owner_rule(approved_source_descriptor,request,row['symbol'])
    viability=({'leaves':{'ETF_VIABLE_01':{'truth':'NOT_APPLICABLE'}},
        'status':'NOT_APPLICABLE_OWNER_RULE','result':'NOT_APPLICABLE','verified':False,'owner_rule':owner_rule,
        'call_trace':['OWNER.Joseph_QQQ.ETF_VIABLE_01_NOT_APPLICABLE']} if owner_rule else
        etf_viability_audit(row,request) if row['native_product_identity'].get('asset_type')!='INDIVIDUAL_STOCK' else
        {'leaves':{'preregistered_thesis_contract':{'truth':'UNKNOWN'}},
            'call_trace':['V82.CMR6.individual_thesis_input_required'],'scope':'INDIVIDUAL_STOCK__NOT_ETF_VIABILITY'})
    fundamental_facts={k:tri(v['truth']) for k,v in viability['leaves'].items()}
    fundamental=both(*fundamental_facts.values())
    credit=(row.get('macro_observations') or {}).get('credit',{}).get('risk_level','UNKNOWN')
    credit_right=(credit<=1) if isinstance(credit,int) and not isinstance(credit,bool) else None
    credit_base=credit_right if credit!='UNKNOWN' else None
    if credit==2:credit_base=None # Explicit core/high-beta applicability evidence is required.
    hard_gate=core['permission']['hard_gate']
    gate_clear=True if hard_gate=='NOT_TRIGGERED' else False if hard_gate=='TRIGGERED' else None
    price_sources,uncontrollable_event_gap_clear,coverage,left_audit=left_entry_sources(row,request)
    from member_project_price_map import evaluate as project_price_map
    project_map = project_price_map(row,request)
    if project_map is not None and project_map['price_condition'] is not None:
        observed = price_sources['price_map_zone']
        if observed is not None and observed != project_map['price_condition']:
            raise ValueError('MEMBER_PRICE_MAP_SOURCE_CONFLICT')
        price_sources['price_map_zone'] = project_map['price_condition']
        left_audit['price_map_zone'] = {**left_audit['price_map_zone'], 'truth':truth(project_map['price_condition']),
            'status':'BOUND_MEMBER_PROJECT_PRICE_MAP','source_gap':False,'evidence':project_map}
    left_safety=both(gate_clear,neg(down),credit_base,uncontrollable_event_gap_clear)
    target=target_for_symbol(request,row['symbol'],projection=target_projection)
    price_conditions={'valuation_reasonable_or_cheap':value_zone,**price_sources}
    from v82_approved_context import build as build_approved_context
    approved_context,decision=build_approved_context(root,row,request,fundamental=fundamental,
        price_conditions=price_conditions,left_safety=left_safety,source_descriptor=approved_source_descriptor)
    v70=(row.get('macro_observations') or {})
    if v70.get('schema_version')=='Family.W8.V70SafetyDecisions.v1':
        pressure=v70['macro_pressure']['truth']
        if pressure!='UNKNOWN' and approved_context['macro_pressure']!=pressure:
            from livingwater_v82_runtime.approved_decision import evaluate
            # An observed pressure cannot be relaxed by an older aggregate.
            approved_context['macro_pressure']=('TRUE' if 'TRUE' in
                (pressure,approved_context['macro_pressure']) else pressure)
            decision=evaluate(approved_context,core)
    # A supplemental aggregate is a further veto, never a replacement for
    # Work41's separately sourced safety leaves. Reuse the original evaluator
    # if the existing context builder supplied a less restrictive aggregate.
    effective_safety=truth(both(left_safety,tri(approved_context['left_safety'])))
    if approved_context['left_safety']!=effective_safety:
        from livingwater_v82_runtime.approved_decision import evaluate
        approved_context['left_safety']=effective_safety
        decision=evaluate(approved_context,core)
    right=tri(decision['market_predicates']['right'])
    fundamental=tri(approved_context['fundamentals_viable'])
    if owner_rule is not None:fundamental=True # omit the inapplicable term
    modes={k:deepcopy(decision[k]) for k in ('market_predicates','left_inputs','selected_mode','formal_stage','canonical_target_rate','call_trace')}
    modes.update(approved_v10_context=approved_context,approved_v10_analysis=decision,
        native_stage_result={'mode':decision['selected_mode'],'stage':decision['formal_stage'],
            'target_rate':decision['canonical_target_rate'],'reason_codes':decision['reason_codes']},
        stage_required_unknown_fields=decision['stage_audit']['required_unknown_fields'],
        stage_disallowed_fields=decision['stage_audit']['required_false_fields'],
        four_modes={'Base':{'selection_predicate':truth(both(neg(up),neg(right),neg(tri(modes['market_predicates']['left'])))),
                'technical_confirmation_required':False,'reference_stage':'STAGE_1'},
            'Left':{'market_predicate':modes['market_predicates']['left'],
                'reference_stages':['STAGE_'+str(i) for i in range(2,8)],'oversold_required_for_entry':False},
            'Right':{'market_predicate':decision['right_entry']['truth'],'reference_stage':'STAGE_8',
                'complete_entry':deepcopy(decision['right_entry'])},
            'Trend':{'market_predicate':truth(up),'reference_stage_maximum':'STAGE_9'}})
    base_entry=both((Decimal(target['amount'])>0) if target['value_state']=='KNOWN' else None,
        fundamental,legal,credit_base,gate_clear,neg(down))
    if down is True and (up is True or right is True or tri(modes['market_predicates']['left']) is True):
        modes['conflict']={'code':'INCOMPATIBLE_UP_RIGHT_LEFT_AND_DOWN','reconciliation_required':True,
            'native_selected_mode':modes['selected_mode']}
        modes['selected_mode']='UNKNOWN';modes['formal_stage']='UNKNOWN';modes['canonical_target_rate']=None
    modes['call_trace']+=viability['call_trace']
    modes['technical_only_predicates']={'right_confirmation':truth(right_technical),
        'runaway_up':truth(up),'runaway_down':truth(down)}
    modes['four_modes']['Base']['entry_eligibility']=truth(base_entry)
    modes['four_modes']['Base']['entry_reasons']=['APPROVED_LONG_TERM_ALLOCATION','FUNDAMENTALS','LEGAL_VALUATION','CREDIT_SAFETY','HARD_GATE','NOT_RUNAWAY_DOWN']
    if owner_rule is not None:modes['four_modes']['Base']['entry_reasons'].remove('FUNDAMENTALS')
    orders=order_source(request,row.get('owner_order_confirmation'),broker_orders=row.get('broker_order_source'),
        buy_confirmation=row.get('owner_buy_confirmation'));missing=[]
    if modes['canonical_target_rate'] is None:missing.append('canonical_target_rate')
    if target['value_state']!='KNOWN':missing.append('approved_project_target_amount')
    gap_price_value = market.get('observed_close')
    gap_currency = valuation_currency(request, market)
    proof = row.get('same_run_gap_price')
    gap_target_amount = target.get('amount')
    if target['value_state']=='KNOWN' and (not gap_currency or target.get('currency')!=gap_currency):
        gap_target_amount = None
        if proof and gap_currency and proof.get('currency') == gap_currency:
            from fx_conversion import convert
            gap_target_amount = convert(target['amount'],target['currency'],gap_currency,proof.get('fx_observation'))
        if gap_target_amount is None:
            missing.append('verified_same_run_target_FX')
    if not row.get('position_valuation_allowed',False):missing.append('canonical_valuation_price_identity_and_validity')
    if row['holding'].get('quantity_state')!='KNOWN' or row['holding'].get('quantity') is None:
        missing.append('confirmed_position_quantity')
    if orders['status']!='VERIFIED' and not orders.get('complete_for_open_order_exposure'):
        missing.extend(orders.get('remaining_required_fields') or ['active_orders_and_fill_reconciliation'])
    gap={'status':'NOT_RUN_REQUIRED_INPUTS_UNRESOLVED','value':None,'missing_fields':missing,
        'function':'V82.calculate_position_gap','active_orders_defaulted_to_empty':False}
    if orders.get('buy_orders_confirmed_empty'):
        gap['source_bound_inputs']={'active_buy_notional_by_currency':deepcopy(orders['active_buy_notional_by_currency']),
            'active_sell_orders':[] if orders.get('status')=='VERIFIED' and orders.get('active_orders')==[] else deepcopy(orders.get('active_sell_orders')),
            'owner_buy_confirmation':deepcopy(orders['owner_buy_confirmation'])}
    if (orders.get('source') or {}).get('current_owner_business_fact'):
        gap.setdefault('source_bound_inputs',{}).update(confirmed_position_quantity=row['holding'].get('quantity'),
            active_open_buy_quantity='0',active_open_sell_quantity='0',
            projected_position_quantity_before_new_trade=row['holding'].get('quantity'),
            current_owner_order_confirmation=deepcopy(orders['source']))
    if not missing:
        result=dep.calculate_position_gap(project_target_position_amount=gap_target_amount,
            target_rate=modes['canonical_target_rate'],confirmed_position_qty=row['holding']['quantity'],
            canonical_valuation_price=gap_price_value,active_orders=native_orders(root,orders,row['symbol']))
        gap={'status':'COMPUTED','value':{k:str(v) if isinstance(v,Decimal) else v for k,v in asdict(result).items()},
            'function':'V82.calculate_position_gap','currency':gap_currency,'missing_fields':[]}
        modes['call_trace'].append('V82.calculate_position_gap')
    if proof:
        gap['source_bound_target'] = deepcopy(target)
        gap['common_valuation_price'] = {'amount': str(gap_price_value), 'currency': gap_currency}
        gap['same_run_gap_price'] = deepcopy(proof)
    buy_scope=row.get('new_buy_scope')
    if buy_scope is not None and buy_scope.get('additional_buy_authorized') is False:
        gap.update(status='NOT_APPLICABLE_NO_ADDITIONAL_BUY_AUTHORIZATION',value=None,
            inactive_new_buy_input_dependencies=deepcopy(gap.get('missing_fields',[])),missing_fields=[],
            target_amount_invented=False,sell_instruction_created=False)
    reference=[]
    for stage,rate in dep.STAGE_RATE_PCT.items():
        reference.append({'stage':stage,'cumulative_rate':str(rate/100),
            'approved_target_currency':target.get('currency'),
            'reference_target_amount':str(Decimal(target['amount'])*rate/100) if target['value_state']=='KNOWN' else None,
            'scope':'LADDER_REFERENCE_ONLY__NOT_SELECTED_STAGE_OR_ORDER_AMOUNT'})
    # Permission is copied from the original safety arbiter. Missing safety
    # closes new buys; lack of Right/Up confirmations is not its reason.
    permission={'value':bool(core['permission']['new_buy_order_permission']),
        'reason_codes':deepcopy(core['permission']['reason_codes']),
        'scope':'ORIGINAL_CORE_SAFETY_PERMISSION__FULL_EXECUTION_NOT_RUN',
        'right_or_runaway_false_is_not_buy_veto':True,'gap_used_in_permission':False,
        'broker_trade_authorization':request['trade_authorization']}
    if buy_scope is not None and buy_scope.get('additional_buy_authorized') is False:
        permission.update(value=False,scope='PM_NO_ADDITIONAL_BUY_AUTHORIZATION__HOLDING_RISK_ANALYSIS_PRESERVED',
            source_core_permission=bool(core['permission']['new_buy_order_permission']))
        permission['reason_codes'].append('NO_ADDITIONAL_BUY_TARGET_AUTHORIZED')
    groups=gap_matrix(row,target,coverage,orders,left_audit=left_audit)
    if owner_rule is not None:
        for gap_item in groups.get('fundamentals_and_events',[]):
            if gap_item['field']=='ETF viable structural facts':
                gap_item.update(gap_kind='NOT_APPLICABLE_OWNER_RULE',affects=[],repair=None)
    result={'schema_version':'Family.W8.FormalModeConclusion.v1','status':'INCOMPLETE_REQUIRED_FACTS',
        'binding':{'client_id':request['client_id'],'run_id':request['run_id'],
            'owner':deepcopy(request['owner']),'source_db_sha256':request['client_snapshot']['payload']['source_sha256'],
            'request_digest':digest(request),'core_input_digest':digest(row['core_observation']['actual_inputs'])},
        'classification':deepcopy(row['native_product_identity']),'scenario_class':deepcopy(row['scenario_class']),
        'valuation_validity':{'native_result':deepcopy(valuation),'source_metrics':deepcopy(row['valuation_observations'])},
        'fundamentals_viability_facts':{k:'NOT_APPLICABLE' if owner_rule else truth(v) for k,v in fundamental_facts.items()},
        'etf_viability_audit':viability if row['native_product_identity'].get('asset_type')!='INDIVIDUAL_STOCK' else None,
        'individual_thesis_audit':viability if row['native_product_identity'].get('asset_type')=='INDIVIDUAL_STOCK' else None,
        'left_safety_inputs':{'hard_gate_clear':truth(gate_clear),'not_runaway_down':truth(neg(down)),
            'credit_allows_normal_addition':truth(credit_base),
            'uncontrollable_event_gap_negations_absent':truth(uncontrollable_event_gap_clear)},
        'left_entry_source_audit':left_audit,
        **modes,'approved_project_target':target,'nine_stage_reference':reference,'order_source':orders,
        'deployment_gap':gap,'buy_permission':permission,'event_coverage':coverage,
        'gap_groups':groups,'trade_action':'NO_TRADE','deployment_status':'NOT_RUN'}
    if v70.get('schema_version')=='Family.W8.V70SafetyDecisions.v1':
        result['macro_safety_source_audit']={k:deepcopy(v70[k]) for k in
            ('source_sha256','source_reference','credit','macro_pressure','remaining_dependencies')}
    if buy_scope is not None:
        result['new_buy_scope']=deepcopy(buy_scope)
        result['deployment_status']='NOT_APPLICABLE_NO_ADDITIONAL_BUY_AUTHORIZATION'
    result['conclusion_digest']=digest(result)
    return result


def etf_viability_audit(row,request):
    from etf_structure_source import ISSUER_PRODUCT_PATHS, evaluate_etf_structure
    identity = row['native_product_identity']
    product_evidence = identity.get('product_evidence')
    if product_evidence is None and row['symbol'] in ISSUER_PRODUCT_PATHS:
        # Member Menu04 stores the validated classification evidence directly.
        product_evidence = identity.get('grade_evidence')
    return evaluate_etf_structure(row.get('issuer_facts'), request, row['symbol'], product_evidence,
                                  row.get('registered_issuer_structure'))


def gap_matrix(row,target,coverage,orders,*,left_audit=None):
    def item(field,kind,source,impact,repair):
        return {'field':field,'gap_kind':kind,'existing_source':source,'affects':impact,'repair':repair}
    return {
        'valuation_and_pit':[
            item('valuation.FORWARD_PE.frequency/valid_until','SOURCE_METADATA_MISSING',deepcopy(row['valuation_observations']),
                ['legal valuation','Left price branch','Stage'], 'Bind provider-specific release/validity contract; do not invent a global age limit'),
            item('qV/qP required history','NATIVE_PRODUCERS_CONNECTED__SOURCE_QUALIFICATION_REQUIRED',
                deepcopy((row.get('formal_conclusion') or {}).get('approved_v10_analysis',{})),
                ['Left Stage3-7','Trend Stage8/9'], 'Native PV2/PV3 consume own-metric PIT history and corporate-action/calendar-qualified wealth; retain exact source reasons')],
        'fundamentals_and_events':[
            item('ETF viable structural facts','SOURCE_FACTS_MISSING','Issuer structure and dated fundamentals; no complete current structural assertions',
                ['Base entry','Left','Right','Stage','buy permission'], 'Bind active fund/mandate/NAV/redemption/termination and authorized exposure facts'),
            item('event coverage/checkpoint',coverage['status'],coverage,
                ['safety','event-dependent T+1','buy permission'], 'Run required-domain event producer and bind cutoff/checkpoint; confirmed absence only after successful coverage')],
        'market_identity_calendar_fx':[
            item('left.price_map_zone/near_confirmed_low/near_important_ma_or_support/meaningful_drawdown',
                'SOURCE_BINDING_CONNECTED__SEE_PER_LEAF_SPEC_AND_SOURCE_GAPS',
                {'history_path':row['market']['source_path'],'rule':'V82 Work41-A; v1.0 PV2/PV3',
                    'leaf_audit':deepcopy(left_audit)},
                ['Left price OR branches'], 'Reuse original approved source-owner predicates; unresolved definitions/sources stay UNKNOWN. MA20_OK and maturity are not Left entry votes'),
            item('price basis/session availability','SOURCE_ATTESTATION_MISSING','Exact symbol historical cache and issuer identity',
                ['canonical valuation price','weekly/monthly context','gap'], 'Bind provider field basis and actual market-session/availability receipts'),
            item('same-run reporting FX','SOURCE_FACT_MISSING','Target source currency differs from IB USD',
                ['target unit conversion','gap'], 'Read a same-run sourced FX observation; retain original TWD target and source precision')],
        'targets_orders_exposure':[
            item('approved target amount','MAPPED_FROM_EXISTING_SOURCE' if target['value_state']=='KNOWN' else 'NO_UNIQUE_APPROVED_TARGET',
                target,['target','gap'],'Explicit original amount is used; no current NAV substitution or absent-row zero'),
            item('active order details/reconciliation',
                'MAPPED_FROM_BROKER_WORKING_EXPOSURE' if orders.get('complete_for_open_order_exposure') else
                'MAPPED_FROM_OWNER_CONFIRMATION' if orders['status']=='VERIFIED' else
                'MAPPED_OWNER_BUY_ABSENCE__SELL_SIDE_UNRESOLVED' if orders.get('buy_orders_confirmed_empty') else 'SOURCE_DETAILS_MISSING',orders,
                [] if orders['status']=='VERIFIED' or orders.get('complete_for_open_order_exposure') else ['projected position','gap','execution safety'],
                'Working-order remaining quantities are included; provider replacement lifecycle caveats remain explicit' if orders.get('complete_for_open_order_exposure') else
                'No open orders confirmed for this owner/account; historical fills are not asserted' if orders['status']=='VERIFIED' else
                'Current buy side is explicitly empty; retain sell-side/fill/other-commitment gaps separately' if orders.get('buy_orders_confirmed_empty') else 'Read original order asset/side/remaining quantity/state/fills; tab count is not a complete ledger'),
            item('lookthrough weights/limits','PRODUCER_AND_REQUIRED_SOURCES_NOT_CONNECTED','Issuer partial holdings and accepted account positions',
                ['fund viability','exposure limits','safety'], 'Map complete dated issuer composition and existing authorized limits, preserving uncovered weights')]
    }
