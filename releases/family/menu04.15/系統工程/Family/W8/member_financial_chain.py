"""Member Menu04 -> existing native FamilyRunner, with no financial defaults.

Trusted upstream producers supply their original request/context/source pack.
This seam checks member/run/approval identity then uses the original assembler,
all original financial guards and Work9/Mentor. It never repairs C7 results.
"""
from copy import deepcopy
from collections import Counter
from hashlib import sha256
from pathlib import Path
from decimal import Decimal
from sqlite3 import Error as SQLiteError
import json
import re
from family_input import digest
from funding_guard import FundingError, amount as exact_amount
from member_market_source import time


def _lines(target):
    lines=target.get('payload',{}).get('draft',{}).get('target_lines',[])
    result={}
    for r in lines:
        key=r['instrument_id']
        if key in result:raise PermissionError('MEMBER_FINANCIAL_DUPLICATE_APPROVED_LINE')
        result[key]=(r.get('ticker'),Decimal(str(r['weight']['value'])),r['target_amount'])
    return result


def read(descriptor,request,symbol):
    raw=Path(descriptor['local_path']).read_bytes()
    if sha256(raw).hexdigest()!=descriptor['sha256']:
        raise PermissionError('MEMBER_FINANCIAL_SOURCE_HASH_MISMATCH')
    data=json.loads(raw)
    if (data.get('schema_version')!='Family.W8.MemberV82FinancialSource.v1'
        or any(data.get(k)!=request.get(k) for k in ('client_id','run_id','evaluation_at'))
        or data.get('asset_id')!=symbol
        or data.get('source_db_sha256')!=request['client_snapshot']['payload']['source_sha256']
        or not data.get('source_reference') or time(data['available_at'])>time(request['evaluation_at'])):
        raise PermissionError('MEMBER_FINANCIAL_SOURCE_SCOPE_OR_TIME_MISMATCH')
    pack=deepcopy(data['pack']);child=pack['request']
    if (any(child.get(k)!=request[k] for k in ('client_id','run_id','evaluation_at'))
        or child.get('client_snapshot',{}).get('payload')!=request['client_snapshot']['payload']
        or child.get('owner',{}).get('client_id')!=request['client_id']
        or any(not child['owner'].get(k) for k in ('account','broker','currency','funding_domain'))
        or child.get('trade_authorization')!='NONE'
        or any(k in pack for k in ('member_v82_report','analysis_report'))):
        raise PermissionError('MEMBER_FINANCIAL_REQUEST_BINDING_MISMATCH')
    original,actual=_lines(request['confirmed_target']),_lines(child['confirmed_target'])
    if set(original)!=set(actual) or child['confirmed_target'].get('target_version')!=request['confirmed_target'].get('target_version'):
        raise PermissionError('MEMBER_FINANCIAL_APPROVAL_VERSION_MISMATCH')
    for key,(ticker,weight,money) in original.items():
        supplied=actual[key]
        if (supplied[:2]!=(ticker,weight) or money.get('value_state')!='KNOWN'
            or supplied[2].get('value_state')!='KNOWN' or money.get('currency')!=supplied[2].get('currency')
            or Decimal(str(money['amount']))!=Decimal(str(supplied[2]['amount']))):
            raise PermissionError('MEMBER_FINANCIAL_APPROVED_MONEY_BASE_UNBOUND_OR_CHANGED')
    bundle=pack.get('native_bundle') or pack.get('native_sources',{}).get('native_bundle') or child.get('native_bundle') or {}
    if bundle.get('stock_request',{}).get('asset_context',{}).get('asset',{}).get('asset_id')!=symbol:
        raise PermissionError('MEMBER_FINANCIAL_NATIVE_ASSET_MISMATCH')
    return pack


def _plan_commitment_matches(receipt, canonical_amount):
    if (any(not isinstance(receipt.get(key), str) or not receipt[key].strip()
            for key in ('slice_cycle_id', 'intent_id'))
            or type(receipt.get('already_committed')) is not bool
            or receipt.get('broker_cash_reserved') is not False or receipt.get('trade_action') != 'NO_TRADE'):
        return False
    try:
        planned = exact_amount(receipt.get('planning_commitment'))
        newly_committed = exact_amount(receipt.get('new_commitment'))
        expected = exact_amount(canonical_amount['amount'])
    except (FundingError, KeyError, TypeError):
        return False
    return planned == expected > 0 and newly_committed == (0 if receipt['already_committed'] else planned)


def _verified_plan_receipt(receipt, canonical_amount):
    return (receipt.get('status') == 'PERSISTED_REMOTE_VERIFIED'
            and isinstance(receipt.get('file_id'), str) and bool(receipt['file_id'].strip())
            and isinstance(receipt.get('sha256'), str) and bool(re.fullmatch('[0-9a-f]{64}', receipt['sha256']))
            and type(receipt.get('sync_revision')) is int and receipt['sync_revision'] >= 1
            and _plan_commitment_matches(receipt, canonical_amount))


def calculate(root,descriptor,request,symbol,*,runner_factory=None,delivery=None,deferred_plans=None):
    from on_demand_analysis import OnDemandAnalysisProvider
    pack=read(descriptor,request,symbol)
    provider=OnDemandAnalysisProvider(lambda *_:deepcopy(pack),repo_root=root,runner_factory=runner_factory)
    child,runner=provider(request['client_snapshot']['payload'],{'question':request['question']})
    # Original validation still decides C7, target, orders, cash, MIN/lot and
    # eligibility. An input source being present never implies a successful run.
    result=runner.analyze(child) if deferred_plans is None else runner.analyze(child, stage_planning=False)
    native=result.get('native_result') or {}
    complete=result.get('status')=='OK' and native.get('status')=='NATIVE_PIPELINE_COMPLETE'
    actual=(native.get('stock_result') or {}).get('canonical_v82_output',{})
    canonical=(actual.get('canonical_analysis') or {})
    amount=(canonical.get('execution_amount') or {}).get('value')
    positive=isinstance(amount,dict) and Decimal(str(amount['amount']))>0
    financial = {'schema_version':'Family.W8.MemberFinancialChain.v1','status':result.get('status'),
        'client_id':child['client_id'],'run_id':child['run_id'],'owner':child['owner'],'asset_id':symbol,
        'evaluation_at':child['evaluation_at'],'request_digest':digest(child),
        'source_descriptor_digest':digest(descriptor),'source_db_sha256':request['client_snapshot']['payload']['source_sha256'],
        'full_native_pipeline_complete':complete,'formal_deployment_ready':False,
        'drive_persistence_status':'PENDING_DRIVE_BACKUP_UPDATE_READBACK' if positive else 'NOT_REQUIRED_NO_POSITIVE_PLAN',
        'canonical_v82_output':actual or None,'canonical_amount':amount,
        'mentor':result.get('mentor') if complete else None,'native_result':result,
        'issue_codes':deepcopy(result.get('issue_codes',[])),
        'call_trace':['W8.member_financial_chain','W8.OnDemandAnalysisProvider','W5.FamilyRunner.analyze',*result.get('call_trace',[])],
        'trade_authorization':'NONE','trade_action':'NO_TRADE'}

    def finish_plan():
        receipt = result.get('daily_slice_ledger_receipt')
        if deferred_plans is not None:
            from v82_slice_bridge import finalize
            try:
                receipt = finalize(child, result)
            except (OSError, SQLiteError, ValueError) as error:
                code = (str(error) if isinstance(error, (PermissionError, ValueError))
                        else 'MEMBER_LEDGER_LOCAL_PLAN_UNAVAILABLE')
                financial['issue_codes'].append({
                    'code': code, 'producer': 'V82_DAILY_CYCLE_LEDGER',
                    'field_path': 'approved_v10_context.cycle_snapshot',
                })
                return
            if receipt is not None:
                result['daily_slice_ledger_receipt'] = receipt
        if receipt and _plan_commitment_matches(receipt, amount):
            financial['drive_persistence_status'] = 'PENDING_REMOTE_READBACK_AFTER_LOCAL_COMMIT'
            financial['planning_receipt'] = {
                'intent_id': receipt['intent_id'],
                'already_committed': receipt['already_committed'],
                'new_commitment': receipt['new_commitment'],
                'read_back_verified': False,
            }
        if delivery is not None:
            from on_demand_drive_io import Binding
            from v82_ledger_drive import verify_planning_readback
            try:
                if not receipt:
                    raise PermissionError('MEMBER_FINANCIAL_NATIVE_LOCAL_LEDGER_RECEIPT_REQUIRED')
                if not delivery.get('member_db_path') or not delivery.get('member_drive_binding'):
                    raise KeyError('MEMBER_LEDGER_READBACK_INPUT_REQUIRED')
                readback = verify_planning_readback(delivery['member_db_path'],
                    Binding(**delivery['member_drive_binding']), delivery['descriptor'], child, receipt)
                if (not _verified_plan_receipt(readback, amount)
                        or any(readback.get(key) != receipt.get(key) for key in (
                            'intent_id', 'slice_cycle_id', 'before_digest', 'after_digest',
                            'planning_commitment', 'already_committed', 'new_commitment',
                        ))):
                    raise PermissionError('MEMBER_PLAN_RECEIPT_INVALID')
            except (OSError, SQLiteError, ValueError, KeyError) as error:
                if deferred_plans is None and isinstance(error, (PermissionError, ValueError, KeyError)):
                    raise
                if isinstance(error, KeyError):
                    code = 'MEMBER_LEDGER_READBACK_INPUT_REQUIRED'
                elif isinstance(error, (PermissionError, ValueError)):
                    code = str(error)
                else:
                    code = 'MEMBER_LEDGER_READBACK_UNAVAILABLE'
                financial['issue_codes'].append({
                    'code': code, 'producer': 'V82_DAILY_CYCLE_LEDGER',
                    'field_path': 'daily_slice_ledger_receipt',
                })
                return
            result['daily_slice_ledger_receipt'] = readback
            financial['drive_persistence_status'] = 'PERSISTED_REMOTE_VERIFIED'
            financial['formal_deployment_ready'] = complete and native.get('formal_deployment_ready') is True
            if 'planning_receipt' in financial:
                financial['planning_receipt']['read_back_verified'] = True

    if not positive:
        financial['formal_deployment_ready'] = complete and native.get('formal_deployment_ready') is True
    elif deferred_plans is None:
        finish_plan()
    elif complete:
        deferred_plans[symbol] = finish_plan
    return financial


def complete_report(report,request,config,root):
    """Called after immutable component-source replay, once per requested run."""
    descriptors=config.get('financial_sources') or {}
    producers=config.get('financial_producer_sources') or {}
    common_readback = config.get('ledger_delivery_source')
    readbacks = config.get('ledger_delivery_sources') or {}
    has_advice_inputs = report.get('current_portfolio_reference') is not None
    if not descriptors and not producers:
        if has_advice_inputs:
            from member_v82_advice import deliver
            return deliver(report, root, request=request, config=config)
        return deepcopy(report)
    symbols={r['symbol'] for r in report['positions']}
    if (set(descriptors)|set(producers))-symbols:raise PermissionError('MEMBER_FINANCIAL_ASSET_OUTSIDE_APPROVED_UNIVERSE')
    if set(descriptors)&set(producers):raise PermissionError('MEMBER_FINANCIAL_DUPLICATE_PRODUCER_PATH')
    out=deepcopy(report);out['component_report_digest']=report['report_digest']
    reconciliation_source=None
    if config.get('financial_reconciliation_artifact_directory') is not None:
        from member_reconciliation_source import persist,binding
        reconciliation,reconciliation_source=persist(root,request,config,
            config['financial_reconciliation_artifact_directory'])
        if (reconciliation['position_values']!=report.get('source_position_valuations')
            or reconciliation['securities']!=report['all_asset_coverage']['expected']
            or reconciliation['coverage_digest']!=report['all_asset_coverage']['coverage_digest']):
            raise PermissionError('MEMBER_RECONCILIATION_ANALYSIS_SOURCE_VALUES_OR_COVERAGE_MISMATCH')
        if reconciliation.get('current_portfolio_reference')!=report.get('current_portfolio_reference'):
            raise PermissionError('MEMBER_RECONCILIATION_CURRENT_PORTFOLIO_REFERENCE_MISMATCH')
        out['same_run_financial_sources']={'source_descriptor':reconciliation_source,
            'binding_digest':digest(binding(request)),
            'source_digest':reconciliation['digest'],'securities':reconciliation['securities'],
            'account_keys':reconciliation['account_keys'],'reconciliation_attested':False,
            'financial_cycle_initialized':False,'trade_action':'NO_TRADE'}
        out['same_run_financial_facts']=deepcopy(reconciliation.get('financial_facts'))
    from same_run_market_cache import SameRunMarketCache
    observation_cache=SameRunMarketCache()
    safety_sources={key:config[key] for key in ('v70_safety_snapshot_source','v70_safety_window_source') if key in config}
    if config.get('same_round_move_source'):
        safety_sources.update(same_round_move_source=config['same_round_move_source'], macro_source=config['macro_source'])
    deferred_plans = {}
    for row in out['positions']:
        descriptor=descriptors.get(row['symbol'])
        if row['symbol'] in producers:
            from member_financial_producer import produce
            london_source = config.get('market_sources',{}).get(row['symbol']) or {}
            market_options = ({'london_market_source':london_source}
                if (row.get('market') or {}).get('london_current_history') else {})
            observed = row.get('market') or {}
            source = config.get('market_sources', {}).get(row['symbol']) or {}
            if (not market_options and source.get('provider') in ('TWSE_STOCK_DAY', 'IBKR_LAST_DAILY_OBSERVATION')
                    and observed.get('source_descriptor_digest') == digest(source)
                    and observed.get('observed_date') == observed.get('latest_expected_completed_session')
                    and not (config.get('public_history_sources', {}).get(row['symbol']) or {}).get('market_acquisition')):
                market_options['member_history_source'] = source
                market_options['member_product_source'] = config.get('product_sources', {}).get(row['symbol'])
            if (row.get('macro_observations') or {}).get('published_source_window') is not None:
                market_options['v70_safety_sources'] = safety_sources
            if config.get('approved_account_planning_source') is not None:
                market_options['approved_account_planning_source'] = config['approved_account_planning_source']
                market_options['approved_account_db_path'] = config.get('member_db_path')
            attempt,descriptor=produce(root,request,row['symbol'],producers[row['symbol']],
                observation_cache=observation_cache,reconciliation_source=reconciliation_source,
                public_history_sources=config.get('public_history_sources',{}).get(row['symbol']),
                issuer_facts_sources=config.get('issuer_facts_sources'),equity_only=True,**market_options)
            if (row.get('history_source_qualification') is not None
                    and attempt['status'] != 'REGISTERED_FINANCIAL_PRODUCER_FILE_MISSING'):
                if attempt.get('public_history_source_binding',{}).get('digest')!=row['history_source_qualification']['digest']:
                    raise PermissionError('MEMBER_FINANCIAL_PUBLIC_HISTORY_SOURCE_REPLAY_MISMATCH')
            row['financial_source_attempt']=attempt;row['call_trace']+=attempt['call_trace']
            scoped=attempt.get('owner_scoped_financial_result')
            if scoped is not None:
                if any(scoped.get(k)!=request.get(k) for k in ('client_id','run_id','evaluation_at')) or scoped.get('asset_id')!=row['symbol']:
                    raise PermissionError('OWNER_QQQ_FINANCIAL_RESULT_BINDING_MISMATCH')
                if scoped['status']=='SCOPED_FINANCIAL_COMPLETE_NO_NEW_BUY':
                    from owner_qqq_scope import read as read_owner_rule
                    child={**deepcopy(request),'owner':deepcopy(scoped['owner'])}
                    actual_rule=read_owner_rule(scoped['owner_rule']['source_descriptor'],child,row['symbol'])
                    if (actual_rule!=scoped['owner_rule'] or scoped.get('source_db_sha256')!=request['client_snapshot']['payload']['source_sha256']
                        or scoped.get('result_digest')!=digest({k:v for k,v in scoped.items() if k!='result_digest'})
                        or scoped['final_amount']!={'amount':'0','currency':'USD'} or scoped['final_quantity']!='0'):
                        raise PermissionError('OWNER_QQQ_FINANCIAL_SOURCE_REPLAY_MISMATCH')
                    row['owner_scoped_financial_result']=deepcopy(scoped)
                    row['proposed_amount']=deepcopy(scoped['final_amount'])
                    row['proposed_quantity']=scoped['final_quantity']
                    out['summary']['owner_scoped_financial_completed']=out['summary'].get('owner_scoped_financial_completed',0)+1
            row['missing_inputs']=[m for m in row['missing_inputs'] if m['field']!='work3/C7/funding/execution_constraints']
            if descriptor is None:
                for issue in attempt['issues']:
                    if not isinstance(issue,dict):continue
                    row['missing_inputs'].append({'field':issue.get('field_path'),'producer':'ORIGINAL_ASSET_SOURCE_PRODUCER',
                        'reason':issue.get('code'),'kind':issue.get('kind','ORIGINAL_SOURCE_CONTRACT_FAILURE'),
                        'affects':['financial source assembly'],'original_issue':issue})
                row['result_digest']=digest({k:v for k,v in row.items() if k!='result_digest'})
        if descriptor is None:continue
        readback = readbacks.get(row['symbol'], common_readback)
        delivery={'member_db_path':config.get('member_db_path'),'member_drive_binding':config.get('member_drive_binding'),
            'descriptor':readback} if readback is not None else None
        try:
            row['financial_chain'] = calculate(
                root, descriptor, request, row['symbol'], delivery=delivery, deferred_plans=deferred_plans)
        except FileNotFoundError as error:
            if not error.filename or Path(error.filename) != Path(descriptor['local_path']):
                raise
            row['missing_inputs'].append({'field':'financial_source.pack',
                'producer':'ORIGINAL_FAMILY_FINANCIAL_CHAIN','reason':'REGISTERED_FINANCIAL_PACK_FILE_MISSING',
                'kind':'REGISTERED_SOURCE_FILE_REQUIRED','affects':['canonical deployment readiness']})
            row['result_digest']=digest({k:v for k,v in row.items() if k!='result_digest'})
    from member_funding_summary import reconcile as reconcile_member_funding
    funding=reconcile_member_funding(request,out['positions'],
        owner_confirmed_facts=out.get('accepted_owner_financial_facts'),
        current_business_facts=out.get('current_owner_business_facts'),
        ibkr_work6_reference=out.get('ibkr_work6_reference'),
        approved_account_planning=out.get('approved_account_planning'))
    out['member_funding_summary']=funding
    if funding['conserved']:
        funded_equities = {claim['asset_id'] for account in funding['accounts']
                           for claim in account['native_claims']
                           if claim['source_engine'] == 'V82' and Decimal(claim['amount']) > 0}
        for symbol, finish_plan in deferred_plans.items():
            if symbol in funded_equities:
                finish_plan()

        # A household must be able to read back all funded positive plans
        # together from the same original-ID ledger revision.
        affected = []
        receipts = {}
        revisions = set()
        invalid = False
        for row in out['positions']:
            if row['symbol'] not in funded_equities:
                continue
            financial = row.get('financial_chain') or {}
            receipt = financial.get('native_result', {}).get('daily_slice_ledger_receipt') or {}
            remote = receipt.get('status') == 'PERSISTED_REMOTE_VERIFIED'
            if remote or financial.get('formal_deployment_ready') is True:
                affected.append(row)
            if _verified_plan_receipt(receipt, financial.get('canonical_amount')):
                revisions.add((receipt['file_id'], receipt['sync_revision'], receipt['sha256']))
                receipts[row['symbol']] = receipt
            elif remote:
                invalid = True
        intents = Counter(receipt['intent_id'] for receipt in receipts.values())
        cycles = Counter(receipt['slice_cycle_id'] for receipt in receipts.values())
        verified_symbols = sorted(symbol for symbol, receipt in receipts.items()
                                  if intents[receipt['intent_id']] == cycles[receipt['slice_cycle_id']] == 1)
        if invalid or len(verified_symbols) != len(receipts):
            code = 'MEMBER_PLAN_RECEIPT_INVALID'
        elif len(revisions) > 1:
            code = 'MEMBER_PLAN_RECEIPTS_FROM_DIFFERENT_LEDGER_REVISIONS'
        elif len(verified_symbols) != len(funded_equities):
            code = 'MEMBER_PLAN_RECEIPTS_INCOMPLETE'
        else:
            code = None
        if funded_equities:
            required_symbols = sorted(funded_equities)
            out['planning_readback'] = {
                'status': code or 'PERSISTED_REMOTE_VERIFIED',
                'required_symbols': required_symbols,
                'verified_receipt_count': len(verified_symbols),
                'verified_symbols': verified_symbols,
                'pending_symbols': list(required_symbols) if code else [],
                **({'client_id': request['client_id'], 'run_id': request['run_id'],
                    'round_binding': dict(funding['round_binding'])} if 'round_binding' in funding else {}),
            }
        if code:
            for row in affected:
                financial = row['financial_chain']
                financial['formal_deployment_ready'] = False
                financial['drive_persistence_status'] = 'PENDING_COMMON_LEDGER_READBACK'
                if not any(issue.get('code') == code for issue in financial['issue_codes']):
                    financial['issue_codes'].append({
                        'code': code,
                        'producer': 'V82_DAILY_CYCLE_LEDGER',
                        'field_path': 'daily_slice_ledger_receipt',
                    })
                row['proposed_amount'] = None

    for row in out['positions']:
        financial = row.get('financial_chain')
        if financial is None:
            continue
        if row.get('financial_source_attempt') is not None:
            row['financial_source_attempt']['qualified_financial_pack']=financial['full_native_pipeline_complete']
            row['financial_source_attempt']['native_validation_status']=financial['status']
        row['financial_chain']=financial
        row['full_native_pipeline_complete']=financial['full_native_pipeline_complete']
        row['full_native_mentor_reached']=financial['mentor'] is not None
        row['call_trace']+=financial['call_trace']
        row['missing_inputs']=[m for m in row['missing_inputs'] if m['field']!='work3/C7/funding/execution_constraints']
        if not financial['formal_deployment_ready']:
            issues=deepcopy(financial['issue_codes'])
            native=financial['native_result'].get('native_result') or {}
            if native.get('c7_family_pm_gate'):
                issues.append({'code':'C7_PM_CONTRACT_SCHEMA_GATE_PENDING','field_path':'native_result.c7_family_pm_gate',
                    'kind':'PM_INDEPENDENT_ACCEPTANCE_REQUIRED'})
            if financial['drive_persistence_status']=='PENDING_DRIVE_BACKUP_UPDATE_READBACK':
                if row['symbol'] in deferred_plans and not funding['conserved']:
                    issues.append({'code':'MEMBER_SHARED_FUNDING_NOT_RECONCILED','field_path':'member_funding_summary'})
                else:
                    issues.append({'code':financial['drive_persistence_status'],'field_path':'daily_slice_ledger_receipt'})
            elif financial['drive_persistence_status']=='PENDING_REMOTE_READBACK_AFTER_LOCAL_COMMIT':
                issues.append({'code':financial['drive_persistence_status'],'field_path':'daily_slice_ledger_receipt'})
            if not issues:issues=[{'code':'ORIGINAL_RUNTIME_READINESS_NOT_RELEASED','field_path':'native_result.formal_deployment_ready'}]
            for issue in issues:
                row['missing_inputs'].append({'field':issue.get('field_path'),'producer':'ORIGINAL_FAMILY_FINANCIAL_CHAIN',
                    'reason':issue.get('code'),'kind':'NATIVE_CONTRACT_OR_PERSISTENCE_REQUIREMENT',
                    'affects':['canonical deployment readiness'],'original_issue':issue})
        else:
            row['proposed_amount']=financial['canonical_amount']
        row['result_digest']=digest({k:v for k,v in row.items() if k!='result_digest'})
    financial=[r.get('financial_chain') or {} for r in out['positions']]
    if funding['issues']:
        for row in out['positions']:
            f=row.get('financial_chain')
            if f is None:continue
            f['per_asset_formal_deployment_ready']=f['formal_deployment_ready']
            f['formal_deployment_ready']=False
            f['member_funding_reconciliation_status']=funding['status']
            row['missing_inputs'].append({'field':'member_funding_summary','producer':'ORIGINAL_NATIVE_FUNDING_RECONCILIATION',
                'reason':'MEMBER_SHARED_FUNDING_NOT_CONSERVED','kind':'MEMBER_SHARED_FUNDING_REQUIREMENT',
                'affects':['canonical deployment readiness']})
    all_native_complete=bool(financial) and all(f.get('full_native_pipeline_complete') for f in financial)
    all_mentor=bool(financial) and all(f.get('mentor') is not None for f in financial)
    all_complete=all_native_complete and all_mentor and funding['conserved'] and all(f.get('formal_deployment_ready') for f in financial)
    # Native shared cash is conserved in the single member ledger; positive
    # plans stay pending until original-ID remote readback has been verified.
    out['full_native_pipeline_complete']=all_native_complete and funding['conserved']
    out['full_native_mentor_reached']=all_mentor
    out['formal_deployment_ready']=all_complete
    out['summary']['full_financial_native_completed']=sum(bool(f.get('full_native_pipeline_complete')) for f in financial)
    out['summary']['formal_financial_ready']=sum(bool(f.get('formal_deployment_ready')) for f in financial)
    out['summary']['original_financial_producer_attempts']=sum('financial_source_attempt' in r for r in out['positions'])
    out['summary']['original_asset_producer_calls']=sum('W8.AssetSourceProducer' in r.get('financial_source_attempt',{}).get('call_trace',[])
        for r in out['positions'])
    out['summary']['original_financial_packs_created']=sum(bool(r.get('financial_source_attempt',{}).get('created_pack_descriptor')) for r in out['positions'])
    out['summary']['c7_original_source_assemblies']=sum(bool(r.get('financial_source_attempt',{}).get('family_scope_assembly')) for r in out['positions'])
    out['summary']['c7_schema83_sources_assembled']=sum(bool(r.get('financial_source_attempt',{}).get('family_scope_assembly',{}).get('source_descriptor')) for r in out['positions'])
    if all_complete:
        out['status']='FINANCIAL_PIPELINE_COMPLETE'
        out['canonical_result']={r['symbol']:r['financial_chain']['canonical_v82_output'] for r in out['positions']}
        out['mentor']={r['symbol']:r['financial_chain']['mentor'] for r in out['positions']}
    elif funding['issues']:
        out['status']='FINANCIAL_FUNDING_RECONCILIATION_BLOCKED'
        for row in out['positions']:
            row['proposed_amount']=None
            row['result_digest']=digest({k:v for k,v in row.items() if k!='result_digest'})
    elif all_native_complete and all_mentor and funding['conserved']:
        out['status']='FINANCIAL_ANALYSIS_COMPLETE_PENDING_ORIGINAL_GATES'
        out['canonical_result']={r['symbol']:r['financial_chain']['canonical_v82_output'] for r in out['positions']}
        out['mentor']={r['symbol']:r['financial_chain']['mentor'] for r in out['positions']}
    for row in out['positions']:
        pause = row.get('normal_buy_pause')
        if pause:
            row.update(proposed_amount=deepcopy(pause['amount']),proposed_quantity=pause['quantity'])
            row['result_digest']=digest({k:v for k,v in row.items() if k!='result_digest'})
    out['report_digest']=digest({k:v for k,v in out.items() if k!='report_digest'})
    if has_advice_inputs:
        from member_v82_advice import deliver
        return deliver(out, root, request=request, config=config)
    return out
