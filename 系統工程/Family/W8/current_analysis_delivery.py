"""Deliver available holding analysis independently of deployment readiness.

No new investment rule or transaction is introduced. Values and verdicts are
copied from the bound source producers and original V82 components.
"""
from copy import deepcopy
from family_input import digest
from decimal import Decimal
import re
from approved_v04_technical import both,truth

LABELS={'kd_golden_cross':'KD黃金交叉','macd_bear_hist_shrinking_or_positive':'MACD空方柱縮短／翻正',
    'dif_up':'DIF上彎','rsi_improving_or_near_50':'RSI改善／接近50'}


def deliver(row,request,*,repo_root,cash_trial=None,investment=None,tactical=None,fx_observation=None,target_projection=None):
    market=row.get('market') or {};core=(row.get('core_observation') or {}).get('result',{})
    conclusion=row.get('formal_conclusion') or {};approved=market.get('approved_technical') or {}
    metrics=deepcopy(row.get('valuation_observations',[]));valuation=deepcopy(core.get('valuation',{}))
    tech=deepcopy(core.get('technical',market.get('v82_original_aggregation',{})))
    groups=market.get('observed_named_signals',{})
    right_true=[s['name'] for s in groups.get('right_signals',[]) if s['truth']=='TRUE']
    current=next((m for m in metrics if m.get('metric_name')==valuation.get('primary_metric')),None)
    from formal_mode_analysis import target_for_symbol
    judgment=current_judgment(row,repo_root,approved_target=target_for_symbol(request,row['symbol'],projection=target_projection))
    recommendation=recommendation_amounts(row,judgment,repo_root,cash_trial=cash_trial,investment=investment,
        approved_target=target_for_symbol(request,row['symbol'],projection=target_projection),fx_observation=fx_observation,request=request)
    modes=deepcopy(conclusion.get('four_modes',{}));predicate=conclusion.get('market_predicates',{})
    dependencies={
        'Base':['fundamentals_long_term_viable','credit/safety','higher_priority_mode_resolution'],
        'Left':['fundamentals_long_term_viable','left_safety_negations_absent'],
        'Right':['fundamentals_long_term_viable','credit/safety'],
        'Trend':[] if predicate.get('runaway_up')=='FALSE' else ['applicable_trend_stage_inputs']}
    if (conclusion.get('approved_v10_context') or {}).get('fundamentals_viable_applicability')=='NOT_APPLICABLE':
        dependencies={k:[v for v in values if v!='fundamentals_long_term_viable'] for k,values in dependencies.items()}
    for name,mode in modes.items():
        state=mode.get('market_predicate',mode.get('selection_predicate','UNKNOWN'))
        mode['unresolved_dependencies']=dependencies[name] if state=='UNKNOWN' else []
    valuation_view={'native_result':valuation,'primary_observation':current,'other_available_observations':metrics,
        'current_analysis_source_acceptance':bool(current and current.get('current_source_accepted')),
        'historical_pit_verified':bool(current and current.get('historical_publication_time_verified')),
        'publication_time_missing_does_not_erase_value':True}
    facts=row.get('issuer_facts') or {}
    structure=deepcopy(conclusion.get('etf_viability_audit') or conclusion.get('individual_thesis_audit') or {})
    # Structural readiness does not delete dated issuer values/composition.
    structure['available_issuer_facts']={k:deepcopy(facts[k]) for k in
        ('as_of','source_url','stock_count','benchmark','top_ten_weight_pct','regions_pct','metrics') if k in facts}
    target=deepcopy(target_for_symbol(request,row['symbol'],projection=target_projection))
    policy_status=('NOT_SET_IN_BOUND_APPROVED_SOURCE' if not
        request.get('confirmed_target',{}).get('payload',{}).get('draft',{}).get('etf_constraints',{}).get(row['symbol'])
        else 'SEE_SOURCE_LEAF_RESULTS')
    has_data=bool(market.get('numeric') or metrics or facts)
    target_lines=request.get('confirmed_target',{}).get('payload',{}).get('draft',{}).get('target_lines',[])
    matching=[line for line in target_lines if line.get('ticker')==row['symbol']]
    allocation_weight=deepcopy(matching[0].get('weight')) if len(matching)==1 else None
    if allocation_weight is None and target_projection:
        allocation_weight=deepcopy(target_projection.get('targets',{}).get(row['symbol'],{}).get('weight'))
    # The long-term allocation and native stage rate have different denominators.
    # Never turn the latter into a newly approved portfolio weight.
    long_term={'scope':'LONG_TERM_PORTFOLIO_ALLOCATION',
        'weight':allocation_weight,'target_amount':deepcopy(target),
        'status':('ORIGINAL_C6_BASELINE_DERIVED' if target.get('basis')=='ORIGINAL_C6_COMPLETE_APPROVED_TARGET_LOOKUP' else 'SOURCE_BOUND') if target.get('value_state')=='KNOWN' else 'LOOP2_TARGET_PRODUCER_PENDING',
        'owner_input_required':False,'does_not_infer_zero_from_absence':True}
    if long_term['status']=='ORIGINAL_C6_BASELINE_DERIVED':
        source=target_projection['targets'][row['symbol']]
        long_term.update(target_scope=source.get('target_scope'),
            current_exposure_display_groups=deepcopy(source.get('current_exposure_display_groups',[])),
            new_strategic_allocation_created=False)
    round_target={'scope':'CURRENT_ROUND_NATIVE_STAGE_REFERENCE',
        'mode':judgment['mode'],'stage':judgment['stage_reference'],
        'cumulative_rate':judgment['target_rate_reference'],
        'amount':judgment['target_amount_reference'],'currency':judgment['currency'],
        'status':'CALCULATED_REFERENCE' if judgment['target_amount_reference'] is not None else
            'RATE_ONLY' if judgment['target_rate_reference'] is not None else 'DEPENDENT_NATIVE_INPUTS_UNRESOLVED',
        'call_trace':deepcopy(judgment['call_trace']),'formal_deployment_decision':False,
        'not_portfolio_allocation_weight':True}
    result={'schema_version':'Family.W8.CurrentHoldingDelivery.v1',
        'delivery_status':'ANALYSIS_DELIVERED_WITH_LIMITATIONS' if has_data else 'LIMITATION_REPORT_ONLY',
        'analysis_report_delivered':has_data,'native_readiness':row['status'],
        'symbol':row['symbol'],'owner':deepcopy(row['owner']),'holding':deepcopy(row['holding']),
        'classification':deepcopy(row['scenario_class']),'native_product_identity':deepcopy(row['native_product_identity']),
        'current_judgment':judgment,'recommendation':recommendation,'v70_tactical_budget':deepcopy(tactical),
        'valuation':valuation_view,'market':{k:deepcopy(market.get(k)) for k in
            ('observed_date','observed_close','provider','provider_verified_at','source_path','source_sha256','history_quality')},
        'native_component_observations':deepcopy(market.get('v75_original_predicates',{})),
        'technical':{'native_result':tech,'numeric':deepcopy(market.get('numeric',{})),
            'right_confirmation_signals_true':right_true,'ma20_ok':approved.get('ma20_ok','UNKNOWN'),
            'off_low':approved.get('off_low','UNKNOWN'),'timeframe_observations':deepcopy(approved.get('timeframes',{}))},
        'etf_structure':structure,'four_modes':modes,'formal_mode':conclusion.get('selected_mode','UNKNOWN'),
        'formal_stage':conclusion.get('formal_stage','UNKNOWN'),
        'stage_reasons':conclusion.get('stage_required_unknown_fields',[])+
            (['normal_deployment_mode'] if conclusion.get('selected_mode','UNKNOWN')=='UNKNOWN' else []),
        'approved_target':target,'long_term_allocation_target':long_term,
        'current_round_deployment_target':round_target,'owner_exposure_policy_status':policy_status,
        'cumulative_target':{'status':'UNKNOWN' if conclusion.get('canonical_target_rate') is None else 'SEE_FORMAL_STAGE',
            'rate':conclusion.get('canonical_target_rate'),'amount':None},
        'nine_stage_reference':deepcopy(conclusion.get('nine_stage_reference',[])),
        'deployment_gap':deepcopy(conclusion.get('deployment_gap',{'status':'NOT_RUN','missing_fields':['product_specific_deployment_inputs']})),
        'buy_permission':deepcopy(conclusion.get('buy_permission',core.get('permission',{}))),
        'execution_amount':{'status':'NOT_CALCULATED','amount':None,
            'reason':'Execution requires original budget, canonical target, FX, order/fill reconciliation and permission',
            'does_not_block':['valuation','technical','dated_issuer_facts','analysis_delivery']},
        'acceptance':{'analysis_report_delivered':has_data,
            'current_judgment_determined':judgment['mode']!='UNKNOWN',
            'formal_mode_determined':conclusion.get('selected_mode','UNKNOWN')!='UNKNOWN',
            'deployment_amount_calculable':conclusion.get('deployment_gap',{}).get('status')=='COMPUTED',
            'full_04_passed':False,'work9_completed':False},
        'source_refs':deepcopy(row['source_refs']),'call_trace':deepcopy(row['call_trace'])+recommendation['call_trace'],
        'trade_authorization':'NONE','trade_action':'NO_TRADE'}
    text=[f"{row['symbol']}｜{row['scenario_class']['name']}；正式來源持股 {row['holding']['quantity']}。",
        f"持倉原始日期：{row['holding']['observed_at'] or '原件未載明'}；行情日期：{market.get('observed_date','無可用來源')}。"]
    if market.get('numeric'):
        n=market['numeric'];text += [f"來源收盤 {market['observed_close']}；MA20 {n.get('ma20')}，RSI14 {n.get('rsi14')}，ATR14 {n.get('atr14')}。"]
    if current:
        text += [f"估值：{current['metric_name']} {current['current']}，來源日期 {current.get('as_of')}，原V82判斷 {valuation['level']}。"]
        if current.get('current_source_accepted'):
            text += [('採用已核對的當前來源觀測作分析；觀測日不冒充原始財報／發布日期，此結果不作歷史已知證據。' if current.get('as_of_basis') else '採用總經端已核對發布的近期輸入作當下分析；原始發布時間與有效期未補造，此結果不作歷史已知證據。')]
    elif metrics:text += ['估值數值已列出；尚無能合法分級的主指標，未把Trailing PE當Forward PE或套用相同門檻。']
    if tech:
        text += [f"原技術判斷：Right確認 {tech.get('right_confirmation','UNKNOWN')}，Runaway Up {tech.get('runaway_up','UNKNOWN')}，Runaway Down {tech.get('runaway_down','UNKNOWN')}。"]
        if right_true:text += ['右側成立訊號：'+ '、'.join(LABELS.get(k,k) for k in right_true)+'。']
        if market.get('base_facts',{}).get('above_ma20') is False and approved.get('ma20_ok')=='TRUE':
            text += ['收盤仍低於MA20，但符合已批准的1%容差；MA20_OK成立不代表已站回MA20。']
        if approved.get('timeframes'):
            text += ['日／週／月觀測：'+ '／'.join(approved['timeframes'].get(k,{}).get('state','UNKNOWN') for k in ('daily','weekly','monthly'))+'；週月的正式日曆完整性限制另列。']
    if conclusion:
        text += [f"四模式：Base {modes['Base']['selection_predicate']}（Entry {modes['Base']['entry_eligibility']}）；Left {predicate['left']}（價格／估值OR {conclusion['left_inputs']['price_condition_at_least_one']}）；Right {predicate['right']}；Trend {predicate['runaway_up']}。",
            f"正式模式 {result['formal_mode']}／階段 {result['formal_stage']}。估值與技術結果已可用；基本面、信用及必要安全結論不足只限制所依賴的模式成立。",
            f"原安全層買進權限 {result['buy_permission'].get('value')}，原因 {','.join(result['buy_permission'].get('reason_codes',[]))}。"]
    text += ['核准目標及九階參考另列；正式累積目標、部署缺口與可執行金額分開，不以參考表當訂單。',
        ('本人已確認無掛單；未完成的配置與資金條件另列。' if recommendation['order_source']['status']=='VERIFIED' else '目標產製、曝險與掛單缺項不刪除本分析；不推定空掛單或新增上限。')]
    result['analysis_details']='\n'.join(text)
    concise=[text[0]]
    if investment and investment.get('assumed_zero'):
        concise.append('本輪不新增外部資金，新增投入為0；既有現金與持倉保留。')
    if market.get('numeric'):
        n=market['numeric'];concise.append(f"{market['observed_date']}收盤 {market['observed_close']:.2f}；MA20 {n.get('ma20')}，RSI14 {n.get('rsi14')}，ATR14 {n.get('atr14')}。")
    if current:concise.append(f"{current['metric_name']} {current['current']}（{current.get('as_of')}），估值 {valuation['level']}。")
    if tech:concise.append(f"右側技術確認 {tech.get('right_confirmation','UNKNOWN')}（{len(right_true)}項成立）；Runaway Up／Down {tech.get('runaway_up','UNKNOWN')}／{tech.get('runaway_down','UNKNOWN')}。")
    if judgment['mode']!='UNKNOWN':
        concise.append(f"當下判斷 {judgment['mode']}；階段參考 {judgment['stage_reference']}（累積比例 {judgment['target_rate_reference']}）。")
        if judgment['target_amount_reference'] is not None:concise.append(f"目標參考 {judgment['currency']} {judgment['target_amount_reference']}；這是配置參考，不是本次訂單金額。")
    elif conclusion:concise.append(f"目前可用資料尚無法選定模式；核准目標 {target.get('currency')} {target.get('amount')}。")
    if recommendation['confirmed_position_amount'] is not None:
        concise.append(f"現有持倉估值 {recommendation['position_currency']} {recommendation['confirmed_position_amount']}。")
    if recommendation['status']=='CALCULATED':
        concise.append(f"建議補足缺口 {recommendation['buy_gap_currency']} {recommendation['buy_gap_amount']}（目標比例 {recommendation['target_rate']}）；並非下單。")
    elif recommendation['cash_only_trial_buy_ceiling'] is not None:
        assumed_available = any(
            row['field_path'] == 'cash_state.available' and row['assumed_value'] == '0'
            for row in recommendation['cash_assumptions'])
        basis = '缺漏可用現金按0試算' if assumed_available else '本輪可用現金已確認為 0'
        concise.append(f"{basis}：本輪現金可支應買入上限 {recommendation['position_currency']} 0；不代表目標已達成或不需加碼。")
    if recommendation['missing_fields']:
        concise.append('補倉建議金額尚缺：'+'、'.join(recommendation['missing_fields'])+'；比例及現有持倉估值照常提供。')
    approved_decision=conclusion.get('approved_v10_analysis')
    if approved_decision:
        result['approved_rule_summary']={k:deepcopy(approved_decision[k]) for k in (
            'profile_version','right_entry','range_result','maturity','speed','trend_timing','stage_audit','funding_layers')}
        result['approved_rule_summary']['history_features']={k:{name:deepcopy(approved_decision[k].get(name))
            for name in ('value','status','reason_codes')} for k in ('qP','qV')}
        velocity=approved_decision['speed'];state=approved_decision['maturity']['state']
        rate=velocity['mode_rate'];label={'MATURE':'成熟','IMMATURE':'未成熟','UNKNOWN':'資料未齊'}[state]
        concise.append('正常買入切片：成熟度'+label+'；日切片率'+(str(Decimal(rate)*100)+'%' if rate is not None else '未定')+
            '。這是補足缺口的速度，仍須核對日內已用額度、資金及交易條件。')
        layers=approved_decision.get('funding_layers')
        if layers and layers.get('planning_pool') is not None:
            concise.append('已授權規劃資金池 '+request['owner']['currency']+' '+layers['planning_pool']+
                '；已結算現金 '+str(layers.get('settled_execution_cash') or '未定')+'。可動用SGOV尚須轉現、結算及原交易授權，不重複計為現金。')
    result['readable_analysis']='\n'.join(concise)
    result['delivery_digest']=digest(result)
    return result


def current_judgment(row,repo_root,*,approved_target=None):
    """Owner-scoped current judgment; source safety is outside this A request.

    The original selector/stage functions are reused. This output never grants
    execution permission or replaces the original complete deployment contract.
    """
    from formal_mode_analysis import native,tri
    if not row.get('core_observation'):
        return {'scope':'PRODUCT_SPECIFIC_COMPONENT_ANALYSIS',
            'mode':'UNKNOWN','stage_reference':'UNKNOWN','target_rate_reference':None,
            'target_amount_reference':None,'currency':None,'formal_deployment_decision':False,
            'execution_authorized':False,'reason_codes':['ORIGINAL_PRODUCT_ROUTE_RETAINED'],'call_trace':[]}
    c=row.get('formal_conclusion') or {}
    decision=c.get('approved_v10_analysis') or {}
    rate=decision.get('canonical_target_rate')
    target=approved_target if approved_target is not None else c.get('approved_project_target') or {}
    amount=(str(Decimal(target['amount'])*Decimal(rate)) if target.get('value_state')=='KNOWN' and rate is not None else None)
    return {'scope':'CURRENT_HOLDINGS_JUDGMENT__OWNER_REQUESTED_EXISTING_PUBLISHED_INPUTS',
        'mode':decision.get('selected_mode','UNKNOWN'),'stage_reference':decision.get('formal_stage','UNKNOWN'),
        'target_rate_reference':rate,
        'target_amount_reference':amount,'currency':target.get('currency'),
        'formal_deployment_decision':False,'execution_authorized':False,
        'reason_codes':deepcopy(decision.get('reason_codes',['APPROVED_FULL_ENTRY_AND_STAGE_SOURCE_REQUIRED'])),
        'approved_analysis_digest':digest(decision) if decision else None,
        'call_trace':deepcopy(decision.get('call_trace',[]))}


def source_target_in_currency(target,currency,fx_observation=None):
    """Use an explicitly approved money column, never an inferred FX rate."""
    if target.get('value_state')!='KNOWN':return None
    if target.get('currency')==currency:return {'amount':target['amount'],'currency':currency,'source_column':target.get('source_column')}
    if currency not in ('USD', 'TWD'):
        return None
    from fx_conversion import convert
    value=convert(target['amount'],target.get('currency'),currency,fx_observation)
    if value is not None:
        return {'amount':str(value),'currency':currency,'source_column':'DATED_PUBLIC_FX_CONVERSION',
            'fx_observation':deepcopy(fx_observation),'original_source_money':deepcopy(target)}
    if currency!='USD':
        return None
    matches=re.findall(r'US\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)',target.get('source_row',''))
    if len(matches)!=1:
        return None
    return {'amount':matches[0].replace(',',''),'currency':'USD',
        'source_column':'EXPLICIT_APPROVED_USD_COLUMN','source_row':target['source_row'],
        'fx_inferred':False}


def recommendation_amounts(row,judgment,repo_root,*,cash_trial=None,investment=None,approved_target=None,fx_observation=None,request=None):
    """Present native gap math as advice, independently of order submission.

    Unknown orders stay unknown. A confirmed-position gap is computed with no
    orders only as an explicitly named component, never the reconciled gap.
    No unknown money or exchange rate is replaced by zero.
    """
    from formal_mode_analysis import native
    market=row.get('market') or {};target=approved_target if approved_target is not None else (row.get('formal_conclusion') or {}).get('approved_project_target') or {}
    identity=row.get('native_product_identity') or {};registry=identity.get('registry_identity') or {}
    mapping=market.get('analysis_identity_mapping') or {};issuer=row.get('issuer_facts') or {}
    price_source=identity.get('holding_price_currency_source') or {}
    candidates={v for v in (registry.get('quote_currency'),mapping.get('quote_currency'),
        issuer.get('currency'),price_source.get('quote_currency')) if v is not None}
    currency=next(iter(candidates)) if len(candidates)==1 and not price_source.get('registry_conflict') else None
    missing=[];trace=[]
    if currency is None:missing.append('verified_quote_currency')
    price=market.get('observed_close');qty=row.get('holding',{}).get('quantity')
    known_position=currency is not None and price is not None and qty is not None and row.get('holding',{}).get('quantity_state')=='KNOWN'
    confirmed=Decimal(str(price))*Decimal(str(qty)) if known_position else None
    if confirmed is None:missing.append('confirmed_position_quantity_and_valuation_price')
    amount=target.get('amount') if target.get('value_state')=='KNOWN' else None
    approved_no_new_buy=amount is not None and Decimal(str(amount))==0
    if amount is None:missing.append('approved_project_target_amount')
    rate=judgment.get('target_rate_reference')
    if rate is None:missing.append('native_mode_and_stage_target_rate')
    calculation_target=source_target_in_currency(target,currency,fx_observation)
    same_currency=calculation_target is not None
    if amount is not None and not same_currency:missing.append('target_to_position_currency_FX')
    # The formal reconciled result is authoritative when actually computed.
    formal_gap=(row.get('formal_conclusion') or {}).get('deployment_gap',{})
    reconciled=formal_gap.get('value') if formal_gap.get('status')=='COMPUTED' else None
    from formal_mode_analysis import order_source, reference_orders_covered
    if (row.get('owner_order_confirmation') or row.get('owner_buy_confirmation')) and request is None:
        raise PermissionError('OWNER_ORDER_REQUEST_REQUIRED')
    orders = (order_source(request, row.get('owner_order_confirmation'),
                           broker_orders=row.get('broker_order_source'),
                           buy_confirmation=row.get('owner_buy_confirmation'))
              if request is not None else {'status':'UNKNOWN','active_orders':None})
    covered_orders = reference_orders_covered(orders, row['symbol'])
    if reconciled is None and not covered_orders:
        missing.append('active_orders_and_fill_reconciliation')
    order_adjusted_reference=None
    component=None
    retired = (row.get('new_buy_scope') or {}).get('reason') == 'RETIRED_VALU_SHARE_CLASS_LISTING'
    if not retired and same_currency and known_position and rate is not None:
        dep,_,_=native(repo_root)
        gap=dep.calculate_position_gap(project_target_position_amount=calculation_target['amount'],target_rate=rate,
            confirmed_position_qty=qty,canonical_valuation_price=price,active_orders=())
        component={'scope':'CONFIRMED_HOLDINGS_ONLY__ORDERS_NOT_INCLUDED',
            'signed_gap_amount':str(gap.final_deployment_gap_amount),
            'positive_gap_amount':str(gap.positive_deployment_gap),
            'actual_completion_rate':str(gap.actual_completion_rate) if gap.actual_completion_rate is not None else None,
            'is_reconciled_deployment_gap':False}
        trace.append('V82.calculate_position_gap:confirmed_holdings_component_only')
        if orders['status']=='VERIFIED':
            order_adjusted_reference={**deepcopy(component),
                'scope':'OWNER_CONFIRMED_NO_OPEN_ORDERS__CURRENT_STAGE_REFERENCE',
                'is_reconciled_deployment_gap':False,
                'source_reference':orders['source']['source_reference']}
            trace.append('V82.calculate_position_gap:owner_confirmed_no_open_orders')
        elif covered_orders:
            from formal_mode_analysis import native_orders
            adjusted=dep.calculate_position_gap(project_target_position_amount=calculation_target['amount'],
                target_rate=rate,confirmed_position_qty=qty,canonical_valuation_price=price,
                active_orders=native_orders(repo_root, orders, row['symbol'], reference_only=True))
            order_adjusted_reference={'scope':orders['exposure_scope'],
                'signed_gap_amount':str(adjusted.final_deployment_gap_amount),
                'positive_gap_amount':str(adjusted.positive_deployment_gap),
                'active_buy_amount':str(adjusted.active_buy_exposure_amount),
                'active_sell_amount':str(adjusted.active_sell_exposure_amount),
                'is_reconciled_deployment_gap':False,'source_reference':orders['source_reference']}
            trace.append('V82.calculate_position_gap:broker_working_order_exposure')
    trial=cash_trial or {};available=(trial.get('decimal_values') or {}).get('available')
    matching_cash=currency is not None and trial.get('owner')==row['owner'] and trial.get('currency')==currency
    cash_ceiling='0' if matching_cash and available is not None and Decimal(str(available))==0 else None
    formula=None
    if not retired and amount is not None and rate is not None and confirmed is not None and not same_currency:
        formula={'target_amount':str(Decimal(str(amount))*Decimal(str(rate))),
            'target_currency':target.get('currency'),'confirmed_amount':str(confirmed),
            'position_currency':currency,
            'expression':'target_amount - confirmed_amount * FX(position_currency,target_currency) - net_active_order_exposure_in_target_currency'}
    return {'scope':'RECOMMENDATION_ONLY__NO_BROKER_SUBMISSION',
        'approved_no_new_buy':approved_no_new_buy,
        'approved_no_new_buy_source':deepcopy(target) if approved_no_new_buy else None,
        'status':'HISTORICAL_LISTING' if retired else 'CALCULATED' if reconciled else 'PARTIAL',
        'target_rate':rate,'cumulative_target_amount':judgment.get('target_amount_reference'),
        'currency':target.get('currency'),'position_currency':currency,
        'confirmed_position_amount':str(confirmed) if confirmed is not None else None,
        'price_date':market.get('observed_date'),
        'valuation_scope':'SOURCE_MATCHED_ANALYSIS_REFERENCE__NOT_RECONCILED_HELD_VENUE_VALUATION',
        'buy_gap_amount':reconciled.get('positive_deployment_gap') if reconciled and not retired else None,
        'buy_gap_currency':formal_gap.get('currency', target.get('currency')) if reconciled else None,
        'confirmed_holdings_component':component,'unresolved_gap_formula':formula,
        'order_source':orders,'order_adjusted_reference_gap':order_adjusted_reference,
        'calculation_target':calculation_target,
        'cash_only_trial_buy_ceiling':cash_ceiling if not retired else None,
        'cash_assumptions':deepcopy(trial.get('assumptions',[])),
        'reported_cash_balance':(trial.get('decimal_values') or {}).get('total') if matching_cash else None,
        'new_external_funding_amount':investment.get('total_new_investment_amount') if investment else None,
        'new_external_funding_buy_amount':'0' if not retired and investment and investment.get('total_new_investment_amount')=='0' else None,
        'new_external_funding_scope':'EXCLUDES_EXISTING_CASH_AND_SGOV_REDEPLOYMENT',
        'cash_ceiling_is_not_total_deployment_recommendation':True,
        'missing_fields':[] if retired else missing,'call_trace':trace,
        'excess_over_target_is_not_sell_instruction':True,'broker_submission_allowed':False}
