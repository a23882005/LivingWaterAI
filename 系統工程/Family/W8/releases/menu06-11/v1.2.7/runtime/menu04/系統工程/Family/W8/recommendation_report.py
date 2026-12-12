from pathlib import Path
"""Readable menu-04 output from existing results; no financial computation."""
from copy import deepcopy
from decimal import Decimal
from html import escape
from family_input import digest
from formal_mode_analysis import order_result_status

GAPS={'approved_project_target_amount':'Loop2逐檔長期目標尚未產製／綁定',
    'native_mode_and_stage_target_rate':'原生模式／部署階段未定',
    'verified_quote_currency':'報價幣別未核實',
    'confirmed_position_quantity_and_valuation_price':'持股估值必要欄位不足',
    'target_to_position_currency_FX':'換匯來源未接齊',
    'active_orders_and_fill_reconciliation':'本人既有未成交委託待確認'}

from importlib.util import module_from_spec as _display_module, spec_from_file_location as _display_spec


def _account_display():
    spec = _display_spec('family_account_display', Path(__file__).with_name('family_account_display.py'))
    module = _display_module(spec)
    spec.loader.exec_module(module)
    return module


def money(value,currency):
    return '未定' if value is None else f'{currency or "幣別未定"} {Decimal(str(value)):,.2f}'

def percent(value):
    return '未定' if value is None else f'{Decimal(str(value))*100:g}%'


def cash_availability_text(trial, broker_cash):
    """Describe only the effective cash and its verified source or assumption."""
    available = (trial.get('decimal_values') or {}).get('available')
    bank = trial.get('domestic_investment')
    if bank:
        currency, digits = trial['currency'], bank['currency_minor_digits']
        def show(key):
            value = bank[key]
            return money(Decimal(value).scaleb(-digits), currency) if value is not None else '待核'
        text = f"國內交割銀行目前預留投資款 {show('investment_total_minor')}，同帳戶已核可用款 {show('account_available_minor')}。"
        if bank['account_available_minor'] is None or available is None:
            return text + "實際可用款待核，本輪先按 0 試算。"
        if bank['investment_shortfall_minor']:
            text += f"已核可用款比預留投資款少 {show('investment_shortfall_minor')}。"
        return text + f"本輪採 {money(available, currency)}。"
    if available is None:
        return '本輪可用現金待核，尚無試算金額。'
    display = money(available, trial.get('currency'))
    is_zero = Decimal(available) == 0
    if is_zero and any(
            row['field_path'] == 'cash_state.available' and row['assumed_value'] == '0'
            for row in trial['assumptions']):
        return f'可用現金資料缺漏，本輪按 {display} 試算。'

    source = trial['formal_sources'].get('available') or {}
    if source.get('source_kind') == 'MEMBER_CONFIRMED_NET_AVAILABLE':
        settlement = trial.get('confirmed_net_settlement') or {}
        label = '本人核准' if settlement.get('approved_account_cash_effective_at') else '本人確認的已交割可用現金'
    elif source.get('available_state') == 'VERIFIED':
        label = '本戶帳本確認的可用現金'
    else:
        return f'本輪可用現金試算採 {display}，來源待核。'

    prefix = '券商未提供獨立可用現金欄，' if broker_cash is not None and broker_cash.get('available') is None else ''
    if is_zero:
        return f'{prefix}本輪可用現金已確認為 0（{label} {display}）。'
    return f'{prefix}本輪採{label} {display}。'


def approved_target_display(symbol,targets):
    """Merge only the two explicit SGOV roles in this approved allocation.

    This is a client display total, not a physical-role allocation or a new
    deployment target. Missing/duplicate roles and mixed money remain unknown.
    """
    matched=[x for x in targets if x.get('ticker')==symbol]
    result={'status':'UNRESOLVED','weight':None,'amount':None,'currency':None,'roles':[],'display_only':True}
    if len(matched)==1:
        row=matched[0];w=row.get('weight',{});m=row.get('target_amount',{})
        result.update(weight=w.get('value') if w.get('value_state')=='KNOWN' else None,
            amount=m.get('amount') if m.get('value_state')=='KNOWN' else None,
            currency=m.get('currency'),roles=deepcopy(matched),status='SINGLE_SOURCE_TARGET')
    elif symbol=='SGOV' and len(matched)==2 and {x.get('instrument_id') for x in matched}=={'SGOV_BOND','SGOV_DRY'}:
        if (all(x.get('weight',{}).get('value_state')=='KNOWN' and x.get('target_amount',{}).get('value_state')=='KNOWN' for x in matched)
            and len({x['target_amount']['currency'] for x in matched})==1
            and matched[0].get('source_reference_ids')==matched[1].get('source_reference_ids')):
            result.update(status='APPROVED_ROLE_TOTAL_DISPLAY_ONLY',
                weight=str(sum((Decimal(str(x['weight']['value'])) for x in matched),Decimal(0))),
                amount=str(sum((Decimal(str(x['target_amount']['amount'])) for x in matched),Decimal(0))),
                currency=matched[0]['target_amount']['currency'],roles=deepcopy(matched))
    return result


def build(report,request):
    positions=report['analysis_result']['positions']
    requested=report['analysis_result'].get('coverage',{}).get('requested')
    if requested is not None and requested!=len(positions):raise ValueError('RECOMMENDATION_REPORT_POSITION_COVERAGE_MISMATCH')
    mentor={r['item_id']:r for r in report['mentor']['items']}
    targets=request.get('confirmed_target',{}).get('payload',{}).get('draft',{}).get('target_lines',[])
    rows=[];seen=set()
    for p in positions:
        key=p['instrument_id']
        if key in seen or key not in mentor:raise ValueError('RECOMMENDATION_REPORT_COVERAGE_MISMATCH')
        seen.add(key);c=p['current_analysis'];r=c['recommendation'];j=c['current_judgment'];t=c['technical']['native_result']
        matched=[x for x in targets if x.get('ticker')==p['symbol']]
        target_view=approved_target_display(p['symbol'],targets)
        derived=c.get('long_term_allocation_target',{})
        if target_view.get('weight') is None and derived.get('status')=='ORIGINAL_C6_BASELINE_DERIVED':
            projected_money=derived['target_amount']
            target_view={'status':'ORIGINAL_C6_BASELINE_DERIVED','weight':derived['weight']['value'],
                'amount':projected_money['amount'],'currency':projected_money['currency'],
                'basis':'EXISTING_COMPLETE_APPROVAL__NOT_NEW_OPTIMIZED_ALLOCATION'}

        allocation=target_view['weight']
        component=r.get('confirmed_holdings_component');gap=component.get('positive_gap_amount') if component else None
        current={'Right Confirmation':'右側確認','Base Deployment':'基礎部署','Left Overweight':'左側加碼','Trend Deployment':'趨勢部署'}.get(j['mode'],j['mode']) if j['mode']!='UNKNOWN' else '模式未定'
        reasons=[]
        holding_source=p['holding'].get('source_reference')
        if isinstance(holding_source,dict):
            if holding_source.get('source_reference')=='CURRENT_BROKER_POSITION_OMITTED_PENDING':
                reasons.append('本輪持倉待核，含掛單的投入參考缺口暫列待核')
            elif holding_source.get('source_reference')=='COMPLETE_CURRENT_ACCOUNT_OPEN_POSITIONS_ABSENCE':
                reasons.append('本輪同帳完整持倉已核為零股')
        if p['symbol'] in r.get('order_source', {}).get('unreconciled_fill_symbols', ()):
            reasons.append('成交是否已反映在持倉仍待核對，含掛單的投入參考缺口暫列待核')
        if r.get('status') == 'HISTORICAL_LISTING':
            reasons.append('舊掛牌沿用原持倉及核准目標，本輪停止新增投入')
        if r.get('approved_no_new_buy'):
            reasons.append(('既有核准配置基準0%：本基準不新增；持有曝險仍保留，新的策略配置另行計算'
                if derived.get('status')=='ORIGINAL_C6_BASELINE_DERIVED'
                else '正式長期目標0%：不新增；不是立即賣出指示'))
        if c['valuation']['native_result']:reasons.append('估值 '+c['valuation']['native_result'].get('level','UNKNOWN'))
        if t:reasons.append('技術 R_ok '+t.get('right_confirmation','UNKNOWN')+'；Up/Down '+t.get('runaway_up','UNKNOWN')+'/'+t.get('runaway_down','UNKNOWN'))
        bond=c.get('native_component_observations',{})
        for predicate in bond.values():
            native=predicate.get('original_result',{})
            if native.get('assessment_status')=='VALID' and native.get('aggregate_state'):reasons.append(native['aggregate_state'])
        limitations=[GAPS.get(f,f) for f in r['missing_fields'] if f!='active_orders_and_fill_reconciliation']
        if target_view['status']=='APPROVED_ROLE_TOTAL_DISPLAY_ONLY':
            limitations=[f for f in limitations if f!=GAPS['approved_project_target_amount']]
            reasons.append('核准合併目標 '+percent(target_view['weight'])+'，'+money(target_view['amount'],target_view['currency'])+'；角色持倉分帳／部署階段仍待原生結果')
        if limitations:reasons.append('；'.join(limitations))
        if not reasons:reasons.append('已保留來源觀測；尚無可用的原生策略判斷')
        new_amount=r.get('new_external_funding_buy_amount')
        native_funding=c.get('native_funding_advice',{})
        rows.append({'instrument_id':key,'symbol':p['symbol'],'quantity':p['holding']['quantity'],
            'market_date':c['market'].get('observed_date'),'current_judgment':current,
            'approved_allocation_weight':allocation,'approved_target_display':target_view,
            'long_term_allocation_target':deepcopy(c.get('long_term_allocation_target')),
            'current_round_deployment_target':deepcopy(c.get('current_round_deployment_target')),
            'stage_cumulative_rate':j.get('target_rate_reference'),
            'cumulative_target_amount':j.get('target_amount_reference'),'target_currency':j.get('currency'),
            'holding_gap_amount':gap,'holding_gap_currency':r.get('position_currency'),
            'holding_gap_label':('本人已確認無掛單；依已確認持股與當輪階段參考計算' if r.get('order_source',{}).get('status')=='VERIFIED' else '依已確認持股計算，尚未扣除本人既有未成交委託'),
            'order_confirmation_status':r.get('order_source',{}).get('status','UNKNOWN'),
            'order_adjusted_reference_gap':deepcopy(r.get('order_adjusted_reference_gap')),
            'proposed_new_external_buy_amount':new_amount,'new_external_currency':p['owner']['currency'],
            'native_cash_trial_buy_amount':native_funding.get('native_plan',{}).get('execution_amount'),
            'native_cash_trial_status':native_funding.get('status','NOT_RUN'),
            'proposed_existing_asset_redeployment_amount':r.get('buy_gap_amount'),
            'sell_recommendation':deepcopy(mentor[key]['recommendation']['recommended_sell_amount']),
            'net_after_orders_status':order_result_status(r.get('order_source',{'status':'UNKNOWN'})),
            'reason':'；'.join(reasons),'remaining_analysis_fields':limitations,
            'mentor_explanation':mentor[key]['explanation']})
    if len(seen)!=len(mentor):raise ValueError('RECOMMENDATION_REPORT_MENTOR_COVERAGE_MISMATCH')
    headings=['標的／持股','目前判斷','長期配置比／當輪累積目標比','已確認持股缺口¹','本次既有資產建議投入額','原生可用現金試算買入³','本輪新增外部資金買入²','賣出建議金額','簡短理由']
    cells=[]
    for r in rows:
        cells.append([f"{r['symbol']}／{r['quantity']}",r['current_judgment'],
            percent(r['approved_allocation_weight'])+'／'+percent(r['stage_cumulative_rate']),
            money(r['holding_gap_amount'],r['holding_gap_currency']),
            money(r['proposed_existing_asset_redeployment_amount'],r['holding_gap_currency']),
            money(r['native_cash_trial_buy_amount'],r['new_external_currency']),
            money(r['proposed_new_external_buy_amount'],r['new_external_currency']),
            money(r['sell_recommendation'].get('amount'),r['sell_recommendation'].get('currency',r['holding_gap_currency'])),r['reason']])
    all_orders_confirmed=bool(rows) and all(r['order_confirmation_status']=='VERIFIED' for r in rows)
    intro=['第04項持股建議報告已完成；逐檔無法判定的部分已明列。',
        '¹ 依已確認持股計算，尚未扣除本人既有未成交委託。持股缺口不等於本次立即應買金額。',
        '² 新增外部資金與既有現金／資產重新部署分開列示；0只表示該欄的試算金額，不代表全部不買。',
        '³ 原Work3／Work4綁定後執行V82金額規劃；可用現金、既有資產調整金額與掛單後淨額各自核算。',
        '長期配置比是全組合占比；當輪累積目標比是該檔長期目標的部署進度，兩者分開，不要求本人填逐檔比例。',
        '未產生原生賣出金額者標為未定；不將目標超配直接當作賣出指示。',
        '掛單扣除後淨額待確認；其他判斷、缺口與Mentor已交付。']
    if all_orders_confirmed:
        intro[1]='¹ 本人已確認無未成交掛單；持股缺口依當輪階段參考計算，不等於本次立即應買金額。'
        intro[-1]='本人已確認無掛單；其餘配置、模式及資金限制各自列示。'
    owner = request['owner']
    title = _account_display().account_title(owner.get('funding_domain'), owner.get('broker'))
    intro.insert(1, f'本輪帳戶分類為「{title}」。資金與持倉仍按本戶同帳、同幣的已核資料。')
    broker=report.get('broker_readonly_source')
    if broker is not None:
        source=broker['order_source']
        intro.insert(1,'本戶持倉與現金採券商唯讀快照 '+broker['captured_at']+'；原資料庫與核准配置保留。')
        if source.get('complete_for_open_order_exposure'):
            intro[-1]='券商現行掛單共'+str(len(source['active_orders']))+'筆，依剩餘股數計入可計算的原生參考缺口；換單狀態保留核對註記。'
        elif source.get('status') == 'BROKER_WORKING_EXPOSURE_PARTIAL':
            intro[-1]='已保留逐筆核對的券商掛單。掛單資料未齊的標的，扣除掛單後的投入參考列待定。'
        intro.append('券商現金總額 '+money(broker['cash']['total'],request['owner']['currency'])+
            '。融資購買力與帳戶available funds未轉作現金。')
    if report.get('cash_trial') is not None:
        intro.append(cash_availability_text(report['cash_trial'], broker['cash'] if broker is not None else None))
    approval = report.get('approved_account_planning')
    if approval is not None:
        currency = approval['owner']['currency']
        intro.append(f"同筆核准帳本紀錄的總額 {money(approval['cash_snapshot_total'], currency)}，"
                     f"保留款 {money(approval['cash_snapshot_reserved'], currency)}。")
    if (report.get('new_investment_scenario') or {}).get('total_new_investment_amount')=='0':
        intro.insert(1,'本輪不新增外部資金，新增投入為0；既有現金與持倉保留。')
    account=report.get('account_funding_check')
    if account:
        checked=sum(c['status']=='PASSED' for c in account['adapter_checks'].values())
        intro.append('帳戶股債資金核對：'+str(checked)+'檔已通過帳戶／可用現金／股債預算隔離檢查。')
        budget=account.get('known_claims_budget_check')
        if budget and budget['status']=='PASSED':
            values=budget['result']
            counted_classes={c['asset_class'] for c in account['claims']}
            intro.append('已取得原生金額的'+str(account['coverage']['native_amounts_counted'])+'檔合計：股票 '+
                money(values['equity_used'] if 'EQUITY' in counted_classes else None,request['owner']['currency'])+'、債券 '+
                money(values['bond_used'] if 'BOND' in counted_classes else None,request['owner']['currency'])+'。尚有'+
                str(account['coverage']['unresolved_native_decisions'])+'檔金額未定，未以0補入；全戶共同部署保全尚未通過。')
        elif budget and budget['status']=='REJECTED':
            intro.append('已產生的原生金額超出帳戶資金或不符合資金契約，停止合併建議。')
        intro.append('現有SGOV持倉、核准目標與歷史角色金額均未轉成可買股票的現金。')
    sgov=report.get('sgov_role_source')
    if sgov and sgov['status']=='SOURCE_DERIVED_ACCOUNTING':
        roles=sgov['roles']
        intro.append('SGOV來源分帳：實體 '+sgov['physical']['quantity']+' 股；債券用途 '+
            money(roles['sgov_bond_bucket_amount']['amount'],request['owner']['currency'])+'，股票買點彈藥用途 '+
            money(roles['sgov_dry_powder_bucket_amount']['amount'],request['owner']['currency'])+
            '。依既有用途／核准配置作帳務分類，並非新增本人角色確認；不增加可用現金或發出賣出建議。')
    tactical=next((p['current_analysis'].get('v70_tactical_budget') for p in positions if p['current_analysis'].get('v70_tactical_budget')),None)
    if tactical:
        current=tactical.get('current_stock_bond_reference')
        if current:intro.append('本人提供目前股／債參考：'+str(current['stock_percent'])+'%／'+str(current['bond_percent'])+'%；保留為本人提供值，未覆寫正式持倉。')
        intro.append('V70目標股／債風險比例：'+str(tactical['allocation']['S0'])+'%／'+str(tactical['allocation']['B0'])+'%。')
        intro.append('原V70股票戰術總額度：'+str(tactical['allocation']['sTot'])+'%，'+money(tactical['amounts']['stock'],tactical['currency'])+'；此為股票總池額度，非單檔補倉金額。')
    supplement=report.get('bond_market_supplement')
    pool=report.get('v75_macro_inputs') or {}
    if pool.get('usd_pred007_amendment') and request['owner']['currency']=='USD':
        from v75_pred007_source import describe
        intro.append(describe(pool['usd_pred007_amendment']['assessment']))
    for symbol in ('SGOV','SPSB'):
        history=pool.get('income_observations',{}).get(symbol,{}).get('calculation')
        if history:
            intro.append(symbol+' '+history['observed_date']+' 的過去12月現金配息殖利率 '+
                f"{Decimal(history['latest_yield_pct']):.2f}"+'%，在本ETF同口徑近 '+
                f"{Decimal(history['history_years']):.2f}"+' 年的參考序列中已完成比較。採現金配息／未含配息還原的收盤價；與SEC殖利率、到期殖利率分列，不代表配息品質已通過。')
        current=pool.get('canonical_yield_observations',{}).get(symbol,{})
        point=current.get('current') or {}
        if point.get('value') is not None:
            name='官方組合到期殖利率' if current['basis']=='OFFICIAL_PORTFOLIO_YTM' else '官方30-Day SEC Yield'
            reference=current.get('predicate_reference')
            intro.append(symbol+' '+point['observed_date']+' '+name+' '+point['value']+'%；'+
                ('第008項採固定'+str(reference['selected_tenor_months'])+'M Treasury備援，按每週最後公布值比較；此為Treasury基準，保留官方YTM單點。'
                if reference else '第008項仍需同口徑週資料歷史，不以現金配息收益率推算百分位。'))
        quality=(report.get('native_bond_source',{}).get('etf_quality_assessments',{}).get(symbol)
            or pool.get('etf_quality_assessments',{}).get(symbol))
        if quality:
            states=quality['metrics'];labels={'UNKNOWN':'資料未齊','REVIEW_REQUIRED':'需複查',
                'STRUCTURE_OK':'通過','STRUCTURE_ABNORMAL':'異常','LIQUIDITY_OK':'通過','LIQUIDITY_ABNORMAL':'異常',
                'DISTRIBUTION_OK':'通過','DISTRIBUTION_ABNORMAL':'異常','NOT_APPLICABLE':'不適用'}
            intro.append(symbol+' ETF品質：結構 '+labels[states['structure_state']]+'、流動性 '+
                labels[states['liquidity_state_etf']]+'、配息品質 '+labels[states['distribution_quality_state']]+
                '。依已核對的V75 v1.0.3原參數判斷；官網30天價差未代替20交易日資料。')
            from mentor_bridge import distribution_source_text
            distribution=quality.get('calculations',{}).get('distribution_source')
            if distribution:intro.append(distribution_source_text(symbol,distribution))
        from mentor_bridge import ready_data_evidence_notes
        intro.extend(ready_data_evidence_notes(pool.get('ready_data_handoff'),symbol,pool.get('additional_delta_handoff'),pool.get('ib_qa_handoff')))
        from mentor_bridge import plugin_evidence_notes
        intro.extend(plugin_evidence_notes(pool.get('plugin_data_cross_checks'),symbol,pool.get('ib_qa_handoff')))
    from mentor_bridge import official_reply_notes
    intro.extend(official_reply_notes(pool.get('official_reply_status')))
    if supplement:
        intro.append('V75波動率補充來源：MOVE '+supplement['observed_date']+' 為 '+
            f"{Decimal(supplement['metrics']['move']):.2f}"+'，相較 '+supplement['comparison_date']+
            ' 的五營業日變化 '+f"{Decimal(supplement['metrics']['move_pct_change_5bd']):.2f}"+
            '%。此分項已用原生公式重算；其他部署條件及正式新鮮度證據仍各自核對。')
    native_bond=report.get('native_bond_source') or {}
    attempt=native_bond.get('native_runtime_attempt')
    if attempt:
        if attempt.get('runtime_ready') and not attempt['runtime_ready']['output']['formal_output_eligible']:
            intro.append('原生V75已產生最終快照；目前未通過正式部署資格，核准配置與模板差異保留在下方比較。')
        elif attempt.get('runtime_ready'):
            intro.append('原生V75已產生債券組件快照；全戶共同部署仍需完成股票、資金與保全核對。')
        elif attempt.get('status')=='INSUFFICIENT_DATA':
            intro.append('原生V75仍待完整且有效的必要資料，尚未核定本輪債券買進金額；缺項保留，未改成0元或完整通過。')
    markdown='\n\n'.join(intro)+'\n\n| '+' | '.join(headings)+' |\n| '+' | '.join(['---']*len(headings))+' |\n'
    markdown+='\n'.join('| '+' | '.join(str(v).replace('|','／').replace('\n',' ') for v in row)+' |' for row in cells)
    comparison=report.get('native_bond_source',{}).get('advisory_comparison')
    comparison_text=[]
    if comparison:
        comparison_text.append('債券配置比較：現行核准配置保留。下列是V75通用長期地圖的建議差異，並非今日買賣金額。')
        for line in comparison['lines']:
            old=money(line['approved_target_amount'],line['currency']) if line['approved_target_present'] else '原核准配置未列'
            why=('超短公債降低利率敏感度、提供防守核心' if line['asset_id']=='SGOV' else
                '短期投資級公司債補強收息，同時承擔信用風險')
            comparison_text.append(line['asset_id']+'：'+old+'；V75長期比較 '+
                money(line['proposed_long_term_amount'],line['currency'])+'（組合占比 '+
                percent(line['proposed_portfolio_weight'])+'），差額 '+money(line['difference_amount'],line['currency'])+'；'+why+'。')
        comparison_text.append('未推定本人禁止SPSB或公司債，也未新增例外理由；今天能否部署仍取決於原生資格、行情、角色與資金證據。')
        for candidate in comparison.get('candidate_assessments',[]):
            eligible=candidate['native_eligibility']['new_long_term_target_allowed']
            status='可列入評估，今日部署仍待證據' if eligible is True else 'V75規則不建立新配置' if eligible is False else '資格未定'
            comparison_text.append(candidate['asset_id']+'：'+status+'；行情日期 '+
                str(candidate.get('market_date') or '未取得')+'。')
        markdown+='\n\n'+'\n\n'.join(comparison_text)
    markdown+='\n\n'+ '\n\n'.join('### '+r['symbol']+'｜'+str(r['market_date'] or '行情日期未定')+'\n\n'+r['mentor_explanation'] for r in rows)
    body=''.join('<p>'+escape(x)+'</p>' for x in intro)+'<table><thead><tr>'+''.join('<th>'+escape(h)+'</th>' for h in headings)+'</tr></thead><tbody>'
    body+=''.join('<tr>'+''.join('<td>'+escape(str(v))+'</td>' for v in row)+'</tr>' for row in cells)+'</tbody></table>'
    body+=''.join('<p>'+escape(x)+'</p>' for x in comparison_text)
    body+=''.join('<details><summary>'+escape(r['symbol'])+'｜Mentor與來源日期 '+escape(r['market_date'] or '未定')+'</summary><pre>'+escape(r['mentor_explanation'])+'</pre></details>' for r in rows)
    html='<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>第04項持股建議</title><style>body{font:16px system-ui;margin:24px;color:#182333}table{border-collapse:collapse;width:100%}td,th{padding:12px;border:1px solid #ccd4df;text-align:left;vertical-align:top}th{background:#edf3fa}pre{white-space:pre-wrap}details{margin-top:16px}tr:nth-child(even){background:#f7f9fc}</style>'+body+'</html>'
    out={'schema_version':'Family.W8.RecommendationReport.v1','status':'REPORT_COMPLETE_WITH_LIMITATIONS',
        'report_delivery_status':'COMPLETE','scope':'SELECTED_IB_HOLDINGS_RECOMMENDATIONS',
        'client_id':request['client_id'],'run_id':request['run_id'],'positions_returned':len(rows),
        'net_after_orders_status':order_result_status(broker['order_source']) if broker else 'OWNER_CONFIRMED_NO_OPEN_ORDERS' if all_orders_confirmed else 'PENDING_OWNER_ORDER_CONFIRMATION',
        'analysis_status':report['status'],'full_native_deployment_complete':False,
        'rows':rows,'bond_advisory_comparison':deepcopy(comparison),
        'account_funding_check':deepcopy(account),
        'native_bond_run_status':attempt.get('status') if attempt else None,
        'sgov_role_accounting':deepcopy(sgov),
        'markdown':markdown,'html':html,'trade_action':'NO_TRADE'}
    out['digest']=digest(out)
    return out
