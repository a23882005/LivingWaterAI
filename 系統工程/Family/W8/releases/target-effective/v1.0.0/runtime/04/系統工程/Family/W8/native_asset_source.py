"""Produce a source-bound first-asset handoff through the original adapters.

No fixture is used. Original adapter failures stop production with their code,
field and detail. A partial result is not a native bundle or a Mentor result.
"""
from copy import copy,deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import importlib.util
import json
import hashlib
import re
import sys
import uuid

HERE=Path(__file__).resolve().parent
W5=HERE.parent/'W5'
if str(W5) not in sys.path:sys.path.insert(0,str(W5))
if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
from family_input import digest
from family_boundary import prepare_input
from runtime_loader import load_c_module
from official_holdings_source import project_official_holdings
from loop2_cash_scenario import build_cash_overlay, validate_cash_overlay

# V82.md §32.2 lists these eleven classes. Only its explicit examples are
# resolved here. Company classes require their original per-company sources.
FORMAL_CLASSES=('全球股票ETF','美國大型核心ETF','科技／AI／高成長ETF',
    '台灣大型權值ETF','製藥／醫療ETF','美國中小型ETF','半導體ETF',
    '國防／軍工ETF','產業／主題ETF','大型成熟／高品質個股','高Beta／事件型個股')
EXAMPLES={'VT':0,'VWRA':0,'VOO':1,'SPY':1,'QQQ':2,'VGT':2,'0050':3,
          'PPH':4,'XLV':4,'IWM':5,'SOXX':6,'SMH':6,'NATO':7,'ITA':7}


def native_error_path(error):
    if getattr(error,'issues',None):
        issue=error.issues[0]
        return issue.get('field_path') if isinstance(issue,dict) else issue.path
    schema=re.search(r'schema rejection at ([^:]+):',str(error))
    if schema:return schema.group(1)
    money=re.search(r'c7\.contexts\[(\d+)\]\.([a-z_]+)',str(error))
    if money:return '/c7_funding_context/contexts/'+money.group(1)+'/'+money.group(2)
    return 'c7_funding_context.contexts' if getattr(error,'code',None)=='C8C9.W4.C7_DOMAIN_SET' else None


def classification(symbol, source, product_source=None, *, evaluation_at=None):
    text=Path(source['local_path']).read_text(encoding='utf-8-sig')
    from hashlib import sha256
    if sha256(Path(source['local_path']).read_bytes()).hexdigest()!=source['sha256']:
        raise ValueError('CLASSIFICATION_SOURCE_CHANGED')
    if not all(name in text for name in FORMAL_CLASSES):
        raise ValueError('FORMAL_ELEVEN_CLASSES_NOT_IN_SOURCE')
    index=EXAMPLES.get(symbol)
    name=FORMAL_CLASSES[index] if index is not None else 'UNKNOWN'
    framework='第四十九章｜VT／VWRA型' if index==0 else '第四十六章｜QQQ型' if symbol=='QQQ' else None
    extra_framework=('第四十八章｜S&P 500／VOO型' if symbol in ('VOO','SPY') else
        '第五十章｜0050型' if symbol=='0050' else None)
    if framework is None and extra_framework and '# '+extra_framework in text:
        framework=extra_framework
    if framework and '# '+framework not in text:
        raise ValueError('FORMAL_FRAMEWORK_NOT_IN_SOURCE')
    result={'symbol':symbol,'primary_class':name,'primary_framework':framework,
        'formal_class_count':len(FORMAL_CLASSES),'source_reference':source['source_reference'],
        'source_sha256':source['sha256'],'sot_section':'V82.md §32.2 / chapter 49' if index==0 else 'V82.md §32.2',
        'asset_type':None,'asset_grade':'UNKNOWN','grade_evidence':None}
    if product_source is None and symbol in ('CPAI','DYNF','DRAM','VDC','2454'):
        identity_path=HERE/(symbol+'_product_identity.json')
        if identity_path.is_file():
            product_source={'local_path':str(identity_path),'sha256':sha256(identity_path.read_bytes()).hexdigest()}
    if product_source is None and symbol in ('0050','VOO','VEA','00956') and '廣泛分散核心市場結構 → `A`' in text:
        identity_path=HERE/(symbol+'_product_identity.json')
        if identity_path.is_file():
            product_source={'local_path':str(identity_path),'sha256':sha256(identity_path.read_bytes()).hexdigest()}
    if (product_source is None and symbol in ('SOXX','SMH','PPH','NATO')
        and '`SECTOR_ETF / INDUSTRY_ETF / THEME_ETF` → `C`' in text):
        identity_path=HERE/(symbol+'_product_identity.json')
        if identity_path.is_file():
            product_source={'local_path':str(identity_path),
                'sha256':sha256(identity_path.read_bytes()).hexdigest()}
    if (product_source is None and symbol=='VALU' and '廣泛分散核心市場結構 → `A`' in text):
        identity_path=HERE/'VALU_product_identity.json'
        if identity_path.is_file():product_source={'local_path':str(identity_path),'sha256':sha256(identity_path.read_bytes()).hexdigest()}
    if product_source is None and symbol == 'AVGV':
        from equity_product_identity import bundled_avgv_identity
        identity_path = bundled_avgv_identity(evaluation_at)
        if identity_path is not None:
            product_source = {'local_path': str(identity_path),
                'sha256': sha256(identity_path.read_bytes()).hexdigest()}
    if product_source is not None:
        raw=Path(product_source['local_path']).read_bytes()
        if sha256(raw).hexdigest()!=product_source['sha256']:
            raise ValueError('PRODUCT_STRUCTURE_SOURCE_CHANGED')
        product=json.loads(raw)
        facts=product.get('excerpts',[])
        if symbol in ('0050','VOO','VEA','00956'):
            from broad_product_identity import classify as classify_broad_product
            extra=classify_broad_product(symbol,product,text)
            if extra is not None:
                result.update(extra)
                result['grade_evidence']['source_sha256']=product_source['sha256']
                return result
        from equity_product_identity import classify as classify_equity_product
        extra=classify_equity_product(symbol,product,text,evaluation_at=evaluation_at)
        if extra is not None:
            result.update(extra)
            result['grade_evidence']['source_sha256']=product_source['sha256']
            return result
        industry_contracts={
            'SOXX':('iShares Semiconductor ETF','https://www.ishares.com/us/products/239705/ishares-phlx-semiconductor-etf','semiconductor industry'),
            'SMH':('VanEck Semiconductor ETF','https://www.vaneck.com/us/en/investments/semiconductor-etf-smh/overview/','semiconductor industry'),
            'PPH':('VanEck Pharmaceutical ETF','https://www.vaneck.com/us/en/investments/pharmaceutical-etf-pph/overview/','pharmaceutical industry'),
            'NATO':('Future of Defence UCITS ETF','https://hanetf.com/fund/nato-future-of-defence-etf/','defence and cyber defence theme')}
        if symbol in industry_contracts:
            name,url,focus=industry_contracts[symbol]
            if (product.get('schema_version')!='Family.W8.PublicIssuerIdentity.v1'
                or product.get('symbol')!=symbol or product.get('fund_name')!=name
                or product.get('source_url')!=url or product.get('industry_focus')!=focus
                or (symbol=='NATO' and product.get('isin')!='IE000OJ5TQP4')
                or product.get('is_stock_etf') is not True
                or (product.get('is_thematic') is not True if symbol=='NATO' else product.get('is_single_industry') is not True)
                or product.get('evidence_kind')!='OFFICIAL_ISSUER_PRODUCT_PAGE'
                or '`SECTOR_ETF / INDUSTRY_ETF / THEME_ETF` → `C`' not in text):
                raise ValueError('INDEPENDENT_INDUSTRY_ETF_STRUCTURE_EVIDENCE_REQUIRED')
            framework=('SOXX（iShares Semiconductor ETF）專屬半導體框架' if symbol=='SOXX'
                else '第四十七章｜PPH型' if symbol=='PPH' else '第五十二章｜國防／航太／軍工型' if symbol=='NATO' else None)
            if framework is not None and framework not in text:raise ValueError('FORMAL_INDUSTRY_FRAMEWORK_REQUIRED')
            result.update(asset_type='THEME_ETF' if symbol=='NATO' else 'INDUSTRY_ETF',asset_grade='C',primary_framework=framework,
                grade_evidence={'rule':'V82.md Canonical Asset Grade §2.1',
                    'source_url':url,'source_sha256':product_source['sha256'],
                    'facts':{'fund_name':name,'industry_focus':focus},
                    'basis':'INDEPENDENT_ISSUER_SPECIALIZED_EQUITY_ETF__NOT_BROAD_ETF_IDENTITY'})
            result['analysis_capabilities']=['V82_TECHNICAL_OBSERVATIONS']
            if (symbol in ('SOXX','SMH') and '## 32.8 Semiconductor｜半導體' in text
                and 'Forward P/E → EV/EBITDA → EV/Sales → P/S → FCF Yield' in text):
                result['analysis_capabilities'].append('V82_SEMICONDUCTOR_CORE')
                result['valuation_waterfall']=['FORWARD_PE','EV_EBITDA','EV_SALES','PS','FCF_YIELD']
                result['valuation_rule_source']='V82.md §32.8 Semiconductor'
                if result['primary_framework'] is None:result['primary_framework']='V82.md §32.8 Semiconductor'
            if (symbol=='PPH' and '製藥／醫療ETF：Forward P/E → EV/EBITDA → FCF Yield' in text):
                result['analysis_capabilities'].append('V82_HEALTHCARE_CORE')
                result['valuation_waterfall']=['FORWARD_PE','EV_EBITDA','FCF_YIELD']
                result['valuation_rule_source']='V82.md §32.6 Healthcare ETF'
            if (symbol=='NATO' and '## 32.9 Defense｜國防軍工' in text
                and 'Forward P/E → EV/EBITDA → FCF Yield → EV/Sales' in text):
                result['analysis_capabilities'].append('V82_DEFENCE_CORE')
                result['valuation_waterfall']=['FORWARD_PE','EV_EBITDA','FCF_YIELD','EV_SALES']
                result['valuation_rule_source']='V82.md §32.9 Defence'
            return result
        if symbol=='QQQ':
            if (product.get('symbol')!='QQQ' or product.get('source_url')!='https://www.invesco.com/qqq-etf/en/about.html'
                or 'Nasdaq-100 Index' not in facts or '100 largest non-financial companies listed on the Nasdaq' not in facts
                or '中度集中／成長或大型權值集中，但仍屬Broad核心曝險 → `B`' not in text):
                raise ValueError('QQQ_INDEPENDENT_STRUCTURE_EVIDENCE_REQUIRED')
            result.update(asset_type='BROAD_ETF',asset_grade='B',grade_evidence={
                'rule':'V82.md Canonical Asset Grade §2.1.1',
                'source_url':product['source_url'],'source_sha256':product_source['sha256'],
                'facts':deepcopy(facts),'basis':'NASDAQ100_CONCENTRATED_GROWTH_BROAD_CORE__NOT_GLOBAL_ETF'})
            result['analysis_capabilities']=['V82_QQQ_CORE']
            return result
        contracts={
            'VALU':('https://www.vanguard.co.uk/professional/product/etf/equity/E161/ftse-global-all-cap-ucits-etf-usd-acc.html',
                ('FTSE Global All Cap Index','passive management','physical acquisition',
                 'large-, mid-, and small-cap stocks','developed and emerging markets')),
            'VT':('https://advisors.vanguard.com/investments/products/vt/vanguard-total-world-stock-etf',
                ('FTSE Global All Cap Index','Passively managed','developed and emerging',
                 'large-, mid-, and small-capitalization')),
            'VWRA':('https://www.vanguard.co.uk/professional/product/etf/equity/9679/ftse-all-world-ucits-etf-usd-accumulating',
                ('FTSE All-World Index','passive management','physical acquisition',
                 'large and mid-sized','developed and emerging'))}
        contract=contracts.get(symbol)
        expected_urls = [contract[0]] if contract else []
        if symbol == 'VALU':
            from member_market_source import valu_product_identity
            expected_urls.append(valu_product_identity()['source_url'])
        if (not contract or product.get('symbol')!=symbol or product.get('source_url') not in expected_urls
                or not all(x in facts for x in contract[1])):
            raise ValueError(symbol+'_OFFICIAL_STRUCTURE_EVIDENCE_REQUIRED')
        if symbol=='VALU':
            if (product.get('isin')!='IE000VAHT5T0' or product.get('listing')!={
                'exchange':'XLON','currency':'USD','ticker':'VALU','reuters':'VAVALU.L'}
                or '# 第四十九章｜VT／VWRA型' not in text):
                raise ValueError('VALU_INDEPENDENT_LONDON_ETF_EVIDENCE_REQUIRED')
            result.update(primary_class=FORMAL_CLASSES[0],primary_framework='第四十九章｜VT／VWRA型',
                sot_section='V82.md §32.2 / chapter 49; independent VALU issuer/listing')
        if symbol=='VWRA' and (product.get('isin')!='IE00BK5BQT80' or
                product.get('listing')!={'exchange':'XLON','currency':'USD','reuters':'VWRA.L'}):
            raise ValueError('VWRA_INDEPENDENT_LISTING_EVIDENCE_REQUIRED')
        if '廣泛分散核心市場結構 → `A`' not in text:
            raise ValueError('FORMAL_BROAD_DIVERSIFIED_GRADE_RULE_REQUIRED')
        result.update(asset_type='BROAD_ETF',asset_grade='A',grade_evidence={
            'rule':'V82.md Canonical Asset Grade §2.1.1',
            'source_url':product['source_url'],'source_sha256':product_source['sha256'],
            'facts':deepcopy(facts),'basis':'GLOBAL_PASSIVE_DIVERSIFIED_STRUCTURE__NOT_TICKER_DEFAULT'})
        result['analysis_capabilities']=['V82_GLOBAL_ETF_CORE']
    if product_source is None and '單一上市公司之普通股／股票權益' in text:
        catalog_path=HERE/'company_identity_catalog.json'
        if catalog_path.is_file():
            raw=catalog_path.read_bytes();catalog=json.loads(raw)
            proof=catalog.get('items',{}).get(symbol)
            if proof is not None:
                if (catalog.get('schema_version')!='Family.W8.CompanyIdentityCatalog.v1'
                    or proof.get('schema_version')!='Family.W8.CompanyListingIdentity.v1'
                    or proof.get('symbol')!=symbol or proof.get('listing_status')!='LISTED'
                    or not proof.get('source_reference')
                    or not any(row.get('ticker')==symbol and row.get('security_type')=='Common Stock'
                        for row in proof.get('listings',[]))):
                    raise ValueError('COMPANY_COMMON_STOCK_IDENTITY_REQUIRED')
                result.update(asset_type='INDIVIDUAL_STOCK',asset_grade='UNKNOWN',
                    grade_evidence={'basis':'PRODUCT_IDENTITY_DOES_NOT_ESTABLISH_ASSET_GRADE',
                        'source_reference':proof['source_reference'],'source_sha256':sha256(raw).hexdigest()},
                    company_identity=deepcopy(proof),analysis_capabilities=['V82_INDIVIDUAL_COMPONENT_CORE'],
                    valuation_waterfall=[])
                assessment_path=HERE/'company_grade_evidence.json'
                if assessment_path.is_file():
                    assessment_raw=assessment_path.read_bytes()
                    from company_grade_evidence import classify as classify_company_grade
                    assessment=classify_company_grade(symbol,json.loads(assessment_raw),text)
                    if assessment is not None:
                        result.update(assessment)
                        result['grade_evidence']['source_sha256']=sha256(assessment_raw).hexdigest()
                if (symbol in ('NVDA','AVGO') and '## 32.8 Semiconductor｜半導體' in text
                    and 'Forward P/E → EV/EBITDA → EV/Sales → P/S → FCF Yield' in text):
                    result['valuation_waterfall']=['FORWARD_PE','EV_EBITDA','EV_SALES','PS','FCF_YIELD']
                    result['valuation_rule_source']='V82.md §32.8 Semiconductor'
                    result['primary_framework']='V82.md §32.8 Semiconductor'
                    if result['asset_grade']=='D':
                        result['primary_class']=FORMAL_CLASSES[10]
    return result


def cash_trial(snapshot, owner, policy, *, evaluation_at=None, db_path=None,
               run_id='UNBOUND_DIAGNOSTIC', broker_view=None, settlement_proof=None):
    """Apply the explicit cash-only assumption, without changing any source row."""
    if (policy.get('schema_version')!='Family.W8.CashTrialPolicy.v1' or
        policy.get('missing_cash_value')!='0' or not policy.get('source_reference')):
        raise ValueError('EXPLICIT_CASH_TRIAL_POLICY_REQUIRED')
    if owner.get('client_id')!=snapshot['client_id']:
        raise PermissionError('CASH_TRIAL_CLIENT_MISMATCH')
    from member_market_source import time
    from member_settled_funding import trial_available, verify_trial
    from menu04_account_approval import account_cash_view, domestic_cash_details, latest_account_cash_rows

    if settlement_proof is not None:
        verify_trial(settlement_proof, snapshot, owner, run_id)
        if evaluation_at is None:
            evaluation_at = settlement_proof['evaluation_at']
    if evaluation_at is None:
        raise ValueError('CASH_TRIAL_EVALUATION_AT_REQUIRED')
    evaluated = time(evaluation_at)
    if settlement_proof is not None and time(settlement_proof['evaluation_at']) != evaluated:
        raise PermissionError('MEMBER_NET_CASH_TRIAL_MISMATCH')
    eligible = latest_account_cash_rows(snapshot['tables'].get('cash_balance_snapshot', ()), owner, evaluated)
    if len(eligible) > 1:
        raise ValueError('CASH_TRIAL_CASH_SNAPSHOT_AMBIGUOUS')
    latest = eligible[0] if eligible else None

    view=project_official_holdings(snapshot, evaluation_at=evaluation_at)
    total=[]
    for row in view['cash_sources']:
        if (owner.get('broker')=='IBKR' and owner.get('currency')=='USD'
                and row.get('symbol')=='USD_CASH' and row.get('broker_label')=='IB'):
            total.append((row['quantity'],row))
        elif (owner.get('broker')=='IBKR' and row.get('field')=='cash_balance' and row.get('value_state')=='KNOWN'
              and row['source_row'].get('entity_key')=='IB_SCREEN'
              and row.get('currency')==owner['currency']):
            total.append((row['value'],row))
    if len(total)>1:raise ValueError('CASH_TOTAL_SOURCE_AMBIGUOUS')
    values={'total':None,'available':None,'unsettled':None,'reserved':None};facts={}
    row = None
    if total:
        values['total']=str(total[0][0]);facts['total']=deepcopy(total[0][1])
    # Read the existing W1 view rather than inventing an available-cash formula.
    if db_path is not None:
        row = account_cash_view(db_path, snapshot, owner, latest['cash_snapshot_id'] if latest is not None else None)
        if row and row['available_state']=='VERIFIED':
            # W1's currency minor units are source data, never assumed here.
            currency=next(r for r in snapshot['tables']['currency_registry'] if r['currency_code']==owner['currency'])
            exponent=currency.get('minor_digits')
            if exponent is None:raise ValueError('CASH_MINOR_UNIT_SOURCE_REQUIRED')
            scale=Decimal(10)**int(exponent)
            values['available']=str(Decimal(row['available_minor'])/scale);facts['available']=row
            if row.get('reserved_minor') is not None:
                values['reserved']=str(Decimal(row['reserved_minor'])/scale);facts['reserved']=row
    # Verified W1 cash rows retain their original account/currency and precision.
    if latest is not None and latest.get('data_state')=='VERIFIED':
        currencies=[r for r in snapshot['tables']['currency_registry'] if r['currency_code']==owner['currency']]
        if len(currencies)!=1:raise ValueError('CASH_CURRENCY_SOURCE_REQUIRED')
        exponent=currencies[0].get('minor_digits')
        if exponent is None:raise ValueError('CASH_MINOR_UNIT_SOURCE_REQUIRED')
        scale=Decimal(10)**int(exponent)
        for field,col in [('total','reported_cash_minor'),('reserved','reserved_minor')]:
            if latest.get(col) is not None:
                candidate=str(Decimal(latest[col])/scale)
                if values[field] is not None and Decimal(values[field])!=Decimal(candidate):
                    raise ValueError('CASH_SOURCE_CONFLICT:cash_state.'+field)
                values[field]=candidate;facts[field]=deepcopy(latest)
    approved_cash = (settlement_proof or {}).get('approved_account_cash_effective_at')
    historical_facts=None
    historical_broker_cash = None
    if approved_cash is not None and broker_view is None and settlement_proof['broker_source'] is not None:
        raise PermissionError('BROKER_CASH_SETTLEMENT_SOURCE_REQUIRED')
    if broker_view is not None:
        if broker_view['owner']!=owner or broker_view['source_db_sha256']!=snapshot['source_sha256']:
            raise PermissionError('BROKER_CASH_OWNER_MISMATCH')
        if approved_cash is not None and broker_view['source_descriptor_digest'] != settlement_proof['broker_source']:
            if settlement_proof['broker_source'] is not None or time(broker_view['captured_at']) >= time(approved_cash):
                raise PermissionError('BROKER_CASH_SETTLEMENT_SOURCE_MISMATCH')
            historical_broker_cash = {
                'source_descriptor_digest': broker_view['source_descriptor_digest'],
                'captured_at': broker_view['captured_at'], 'cash': deepcopy(broker_view['cash']),
            }
            broker_view = None
    if broker_view is not None:
        historical_facts=deepcopy(facts)
        values={k:None for k in ('total','available','unsettled','reserved')}
        values['total']=broker_view['cash']['total']
        facts={'total':{'source_kind':'BROKER_READONLY_SNAPSHOT',
            'source_descriptor_digest':broker_view['source_descriptor_digest'],
            'captured_at':broker_view['captured_at'],'broker_cash':deepcopy(broker_view['cash'])}}
    if settlement_proof is not None:
        if approved_cash is not None and values['total'] is None and settlement_proof['broker_total'] is not None:
            values['total'] = settlement_proof['broker_total']
            facts['total'] = {'source_kind':'APPROVED_ACCOUNT_PLANNING', 'receipt_digest':settlement_proof['digest']}
        if approved_cash is not None and values['reserved'] is None and settlement_proof.get('cash_snapshot_reserved') is not None:
            values['reserved'] = settlement_proof['cash_snapshot_reserved']
            facts['reserved'] = {'source_kind':'APPROVED_ACCOUNT_PLANNING', 'receipt_digest':settlement_proof['digest']}
        if broker_view is not None or approved_cash is not None:
            trial_available(settlement_proof, values, facts)
    domestic = domestic_cash_details(snapshot, owner, evaluated, row)
    if domestic:
        limit = domestic['usable_investment_minor']
        currency = next(row for row in snapshot['tables']['currency_registry']
                        if row['currency_code'] == owner['currency'])
        digits = currency['minor_digits']
        domestic['currency_minor_digits'] = digits
        if limit is None:
            values['available'] = None
        else:
            capped = Decimal(limit).scaleb(-digits)
            if values['available'] is not None:
                capped = min(capped, Decimal(values['available']))
            values['available'] = str(capped)
    scenario=build_cash_overlay(values,snapshot=snapshot,owner=owner,
        authorization=policy,run_id=run_id)
    validated=validate_cash_overlay(values,scenario,snapshot=snapshot,owner=owner,
        authorization=policy,run_id=run_id)
    # Conflicting or malformed cash remains in the isolated diagnostic context;
    # it cannot become effective native cash or be masked with another zero.
    values=validated['effective_cash']
    out={'owner':deepcopy(owner),'currency':owner['currency'],
        'cash_state':{k:float(Decimal(v)) for k,v in values.items()} if values else None,
        'decimal_values':values,'formal_sources':facts,'assumptions':scenario['assumptions'],
        'scenario':scenario,'issues':validated['issues'],
        'label':'缺漏現金按 0 試算','official_cash_records_changed':False}
    if domestic:
        out['domestic_investment'] = domestic
    if settlement_proof is not None:
        out['confirmed_net_settlement'] = deepcopy(settlement_proof)
        from new_investment_scenario import wire_number
        gross = settlement_proof['broker_total']
        reserved = settlement_proof.get('cash_snapshot_reserved')
        out['verified_cash_state'] = {'available':wire_number(settlement_proof['net_available']),
                                      'total':wire_number(gross) if gross is not None else None,
                                      'reserved':wire_number(reserved) if reserved is not None else None,
                                      'unsettled':None}
        if domestic:
            out['verified_cash_state']['available'] = (wire_number(values['available'])
                if domestic['usable_investment_minor'] is not None and values else None)
    if historical_facts is not None:out['superseded_db_cash_sources']=historical_facts
    if historical_broker_cash is not None:out['superseded_broker_cash_source']=historical_broker_cash
    return out


class AssetSourceProducer:
    """Trusted raw snapshot/approval -> original Work3 -> original Work4.

    The bootstrap contains existing approval/account proofs, never a native
    bundle. The member snapshot is freshly supplied by the official menu.
    """
    def __init__(self, *, repo_root, request_seed, context_seed, cash_policy,
                 classification_source, source_commit, focus_symbol='VT',db_path=None,product_source=None,
                 flow='HOLDINGS_ANALYSIS', analyze_all=True,alternative_source_dir=None,issuer_facts_source=None,
                 product_sources=None,issuer_facts_sources=None,new_investment_policy=None,account_presence_policy=None,v70_strategic_policy=None,fx_observation=None,order_confirmation=None,loop2_target_projection_policy=None,official_target_base_source=None,bond_market_supplement_source=None,v75_macro_source_manifest=None,verified_macro_feed_source=None,broker_snapshot_source=None,qualified_equity_source_manifest=None,core_sources=None,run_binding=None,observation_cache=None,family_c7_assembly_inputs=None,member_settlement_sources=None,approved_account_planning_source=None):
        self.root=Path(repo_root);self.req=deepcopy(request_seed);self.ctx=deepcopy(context_seed)
        self.broker_snapshot_source=deepcopy(broker_snapshot_source)
        self.qualified_equity_source_manifest=deepcopy(qualified_equity_source_manifest)
        self.core_sources=deepcopy(core_sources or {})
        self.run_binding=deepcopy(run_binding)
        self.observation_cache=observation_cache
        self.family_c7_assembly_inputs=deepcopy(family_c7_assembly_inputs)
        self.member_settlement_sources=deepcopy(member_settlement_sources)
        self.approved_account_planning_source=deepcopy(approved_account_planning_source)
        self.policy=deepcopy(cash_policy);self.class_source=deepcopy(classification_source)
        self.source_commit=source_commit;self.symbol=focus_symbol
        self.db_path=db_path
        self.new_investment_policy=deepcopy(new_investment_policy)
        self.account_presence_policy=deepcopy(account_presence_policy)
        self.v70_strategic_policy=deepcopy(v70_strategic_policy)
        self.fx_observation=deepcopy(fx_observation)
        self.order_confirmation=deepcopy(order_confirmation)
        self.loop2_target_projection_policy=deepcopy(loop2_target_projection_policy)
        self.official_target_base_source=deepcopy(official_target_base_source)
        self.bond_market_supplement_source=deepcopy(bond_market_supplement_source)
        self.v75_macro_source_manifest=deepcopy(v75_macro_source_manifest)
        self.verified_macro_feed_source=deepcopy(verified_macro_feed_source)
        if account_presence_policy is not None and (account_presence_policy.get('schema_version')!='Family.W8.AccountPresencePolicy.v1'
                or account_presence_policy.get('client_id')!=self.req['client_id']):
            raise PermissionError('ACCOUNT_PRESENCE_POLICY_CLIENT_MISMATCH')
        self.product_source=deepcopy(product_source)
        if flow not in ('HOLDINGS_ANALYSIS','V82_ANALYSIS','V82_FINANCIAL','DEPLOYMENT'):
            raise ValueError('INVALID_MENU04_INTERNAL_FLOW')
        self.flow=flow;self.analyze_all=analyze_all
        self.native_funding_advice_enabled=True
        self.alternative_source_dir=alternative_source_dir
        self.issuer_facts_source=issuer_facts_source
        self.product_sources=deepcopy(product_sources or {})
        # Public issuer identity; no member holdings or financial input in this
        # source. VT evidence is never copied to the QQQ route.
        qqq=HERE/'QQQ_product_identity.json'
        if qqq.is_file() and any(p.get('ticker')=='QQQ' for p in
                self.req.get('client_snapshot',{}).get('payload',{}).get('tables',{}).get('portfolio_instrument',[])):
            self.product_sources.setdefault('QQQ',{'local_path':str(qqq),
                'sha256':hashlib.sha256(qqq.read_bytes()).hexdigest()})
        self.issuer_facts_sources=deepcopy(issuer_facts_sources or {})
        self.approved_rule_profile=None
        from approved_v04_technical import load_profile
        self.approved_rule_profile=load_profile(HERE/'owner_approved_v10.json')
        # Retain the existing single-source configuration without copying one
        # product's evidence into any other product's route.
        if product_source is not None:self.product_sources.setdefault('VT',deepcopy(product_source))
        if issuer_facts_source is not None:self.issuer_facts_sources.setdefault('VT',deepcopy(issuer_facts_source))

    def continue_financial(self,snapshot,payload,request,context,analysis,assembly,analysis_issues):
        """Resume the original joint financial chain after stock analysis.

        A quote, an analysis result or a cash trial never substitutes for the
        original C7 account, portfolio and shared-funding source contracts.
        The original deployment path retains bond checks for its bond leg.
        """
        if assembly.get('source_descriptor') is None:
            return {'request':request,'trusted_context':context,'source_production':{
                'status':'SOURCE_STAGE_INCOMPLETE','analysis_report':analysis,
                'family_scope_assembly':assembly,
                'financial_continuation':{'status':'ORIGINAL_C7_SOURCE_REQUIRED',
                    'analysis_completed':True,'native_financial_dispatch_attempted':False},
                'source_validation_issues':deepcopy(analysis_issues)+deepcopy(assembly['issues']),
                'call_trace':['W8.AssetSourceProducer:V82_ANALYSIS',*analysis['call_trace'],
                    'W8.AssetSourceProducer:financial_continuation',*assembly['call_trace']],
                'no_financial_engine_or_ledger_claimed':True}}
        continuation=copy(self)
        continuation.req=deepcopy(request);continuation.ctx=deepcopy(context)
        continuation.ctx.pop('equity_analysis_symbol',None)
        continuation.ctx['family_c7_scope_source']=deepcopy(assembly['source_descriptor'])
        continuation.ctx['family_c7_source_assembly_digest']=assembly['digest']
        continuation.flow='DEPLOYMENT'
        # This is the existing full assembler/FamilyRunner route, including
        # the actual bond leg and shared cash checks, with the same run clock.
        try:
            return continuation(snapshot,payload)
        except (ValueError,PermissionError) as error:
            match=re.match(r'([A-Z][A-Z0-9_.]+)(?:[: ]|$)',str(error))
            issue={'code':getattr(error,'code',None) or (match.group(1) if match else type(error).__name__),
                'message':str(error),'field_path':native_error_path(error) or 'joint_financial.original_sources',
                'kind':'ORIGINAL_SOURCE_CONTRACT_FAILURE'}
            return {'request':request,'trusted_context':context,'source_production':{
                'status':'SOURCE_STAGE_INCOMPLETE','analysis_report':analysis,
                'family_scope_assembly':assembly,
                'financial_continuation':{'status':'ORIGINAL_JOINT_FINANCIAL_SOURCE_REJECTED',
                    'analysis_completed':True,'native_financial_dispatch_attempted':True,
                    'original_source_issue':deepcopy(issue)},
                'source_validation_issues':deepcopy(analysis_issues)+[issue],
                'call_trace':['W8.AssetSourceProducer:V82_ANALYSIS',*analysis['call_trace'],
                    'W8.AssetSourceProducer:financial_continuation',*assembly['call_trace'],
                    'W8.AssetSourceProducer:DEPLOYMENT:original_source_rejected'],
                'no_financial_engine_or_ledger_claimed':True}}

    def __call__(self,snapshot,payload):
        if snapshot!=self.req['client_snapshot']['payload']:
            raise PermissionError('PRODUCER_APPROVAL_SNAPSHOT_CHANGED')
        req=deepcopy(self.req);ctx=deepcopy(self.ctx)
        equity_only = self.flow in ('V82_ANALYSIS','V82_FINANCIAL')
        if equity_only:
            ctx['equity_analysis_symbol'] = self.symbol
        ctx['sgov_role_strategic_policy']=deepcopy(self.v70_strategic_policy)
        ctx['sgov_role_classification_source']=deepcopy(self.class_source)
        ctx['sgov_role_product_sources']=deepcopy(self.product_sources)
        if not equity_only and self.bond_market_supplement_source is not None:
            ctx['bond_market_supplement_source']=deepcopy(self.bond_market_supplement_source)
        if not equity_only and self.v75_macro_source_manifest is not None:
            ctx['v75_macro_source_manifest']=deepcopy(self.v75_macro_source_manifest)
        if self.verified_macro_feed_source is not None:
            ctx['verified_macro_feed_source']=deepcopy(self.verified_macro_feed_source)
        when=datetime.now(timezone.utc).isoformat();run='family-04-'+uuid.uuid4().hex
        if self.run_binding is not None:
            binding=self.run_binding
            from member_market_source import time
            if (binding.get('client_id')!=snapshot['client_id'] or binding.get('source_db_sha256')!=snapshot['source_sha256']
                or binding.get('owner')!=req['owner'] or not binding.get('run_id')
                or time(binding['evaluation_at'])>time(when)):
                raise PermissionError('MEMBER_FINANCIAL_PRODUCER_RUN_BINDING_MISMATCH')
            when=binding['evaluation_at'];run=binding['run_id']
        req.update(run_id=run,request_id=run+'-request',evaluation_at=when)
        from owner_qqq_scope import read as read_owner_rule
        owner_descriptor=(ctx.get('v82_approved_sources') or {}).get(self.symbol)
        self.owner_qqq_rule=read_owner_rule(owner_descriptor,req,self.symbol)
        req['client_snapshot']['as_of']=when
        # Refresh the actual W3 feed independently; no old result is re-labelled.
        from market_bridge import read_macro_snapshot
        read_options={'source':self.verified_macro_feed_source} if self.verified_macro_feed_source is not None else {}
        if self.run_binding is not None:
            macro=deepcopy(self.run_binding['macro_snapshot'])
            from v10_source_observations import checked_payload
            checked_payload(macro,when)
            path=Path(macro['source_path'])
            if not path.is_absolute():path=self.root/path
            if hashlib.sha256(path.read_bytes()).hexdigest()!=macro['source_sha256']:
                raise PermissionError('MEMBER_FINANCIAL_PRODUCER_MACRO_BYTES_CHANGED')
        else:macro=read_macro_snapshot(self.root,source_commit=self.source_commit,capture_bound=True,**read_options)
        req['macro_snapshot']=macro
        req['evaluation_at']=when if self.run_binding is not None else datetime.now(timezone.utc).isoformat()
        when=req['evaluation_at']  # One post-capture evaluation clock for all native observations.
        if macro.get('capture_receipt'):ctx['macro_capture_digest']=digest(macro['capture_receipt'])
        req['expected_versions']['market']=ctx['expected_versions']['market']=macro['digest']
        official_target = None
        if snapshot['tables'].get('final_target_version'):
            from official_target_input import build as build_official_target
            official_target=build_official_target(snapshot,evaluation_at=req['evaluation_at'],
                base_source=self.official_target_base_source)
        if official_target is not None:
            view,proof=official_target
            req['confirmed_target']=view;ctx['official_target_source']=proof
            ctx['target_hash']=view['target_hash']
            req['expected_versions']['target']=ctx['expected_versions']['target']=str(view['target_version'])
        elif req.get('confirmed_target',{}).get('source_kind')=='EXISTING_APPROVED_DOCUMENT':
            from approved_target_input import enrich_document_target_view
            view,proof=enrich_document_target_view(req['confirmed_target'],ctx['approved_document_target_source'])
            req['confirmed_target']=view;ctx['approved_document_target_source']=proof;ctx['target_hash']=view['target_hash']
            if ctx.get('approved_document_account_scope'):
                ctx['approved_document_account_scope']['source']=deepcopy(proof)
        if self.owner_qqq_rule is not None:
            inputs=self.family_c7_assembly_inputs or {}
            same_run_source=inputs.get('member_reconciliation_source')
            if same_run_source is not None:
                from member_reconciliation_source import read as read_same_run
                normalized=read_same_run(self.root,same_run_source,req)
                reference=normalized.get('current_portfolio_reference') or {}
                current_quote = normalized.get('registered_broker_valuations', {}).get('QQQ')
                if current_quote and current_quote['position']['owner'] == req['owner']:
                    ctx['owner_qqq_account_valuation'] = deepcopy(current_quote)
                    self.fx_observation = deepcopy(current_quote['valuation']['fx_observation'])
                    ctx['owner_qqq_target_fx_source'] = deepcopy(same_run_source)
                elif reference.get('formal_NAV_source_qualified') is True:
                    # Target units use the existing qualified bank reference;
                    # neither account's cash is converted into the other pool.
                    self.fx_observation=deepcopy(reference['reporting_FX'])
                    ctx['owner_qqq_target_fx_source']=deepcopy(same_run_source)
        from native_target_source import produce as produce_native_targets
        if req.get('confirmed_target') is not None:
            native_targets=produce_native_targets(req,self.fx_observation)
            ctx['native_target_source']=native_targets
            req['native_target_source_digest']=digest(native_targets)
        if self.broker_snapshot_source is not None:
            ctx['broker_snapshot_source']=deepcopy(self.broker_snapshot_source)
            req['broker_snapshot_source_digest']=digest(self.broker_snapshot_source)
        if self.qualified_equity_source_manifest is not None:
            ctx['qualified_equity_source_manifest']=deepcopy(self.qualified_equity_source_manifest)
            req['qualified_equity_source_digest']=digest(self.qualified_equity_source_manifest)
        else:
            ctx.pop('qualified_equity_source_manifest',None);req.pop('qualified_equity_source_digest',None)
        ctx.pop('broker_analysis_focus_symbol',None)
        if self.flow=='HOLDINGS_ANALYSIS' and self.broker_snapshot_source is not None:
            ctx['broker_analysis_focus_symbol']=self.symbol
        prepared=prepare_input(req,trusted_context=ctx,analysis_focus_symbol=ctx.get('broker_analysis_focus_symbol'))
        broker_view=prepared.payload.get('broker_snapshot_source')
        found=[r for r in prepared.payload['positions'] if r['source_instrument'].get('ticker')==self.symbol]
        if len(found)!=1:raise ValueError('FOCUS_ASSET_SOURCE_MISSING_OR_AMBIGUOUS')
        held=found[0];asset_class=classification(self.symbol,self.class_source,self.product_sources.get(self.symbol),
            evaluation_at=req['evaluation_at'] if self.symbol == 'AVGV' else None)
        from menu04_account_approval import read as read_account_approval
        approval = read_account_approval(self.approved_account_planning_source, req, db_path=self.db_path)
        if approval is not None:
            ctx['approved_account_planning_source'] = deepcopy(self.approved_account_planning_source)
            ctx['approved_account_db_path'] = str(self.db_path)
        from member_settled_funding import from_sources
        settlement=None
        if approval is not None:
            from member_settled_funding import from_approved_account
            settlement = from_approved_account(req, approval, broker_view)
        elif req['owner']['broker']=='IBKR' and req['owner']['currency']=='USD':
            settlement=from_sources(req,self.member_settlement_sources,broker_view)
        trial=cash_trial(snapshot,req['owner'],self.policy,evaluation_at=req['evaluation_at'],
            db_path=self.db_path,run_id=run,broker_view=broker_view,settlement_proof=settlement)
        if self.flow=='DEPLOYMENT' and trial['issues']:
            raise ValueError(trial['issues'][0]['code']+':'+trial['issues'][0]['field_path'])
        if self.flow=='DEPLOYMENT' and self.run_binding is not None:
            if self.family_c7_assembly_inputs is not None and ctx.get('family_c7_scope_source') is None:
                from family_c7_source_assembly import assemble_original_producers
                assembly=assemble_original_producers(self,req,ctx,prepared,trial)
                if assembly.get('source_descriptor') is None:
                    return {'request':req,'trusted_context':ctx,'source_production':{
                        'status':'SOURCE_STAGE_INCOMPLETE','source_validation_issues':assembly['issues'],
                        'family_scope_assembly':assembly,
                        'call_trace':['W8.AssetSourceProducer:original_member_bootstrap','W5.prepare_input',*assembly['call_trace']],
                        'independent_member_stock_components_already_computed':True,
                        'no_financial_engine_or_ledger_claimed':True},
                        'source_metadata':{'client_id':req['client_id'],'run_id':run,'source_db_sha256':snapshot['source_sha256']}}
                ctx['family_c7_scope_source']=deepcopy(assembly['source_descriptor'])
                ctx['family_c7_source_assembly_digest']=assembly['digest']
            from deployment_c7_sources import member_scope_preflight
            missing=member_scope_preflight(req,ctx)
            if missing is not None:
                return {'request':req,'trusted_context':ctx,'source_production':{
                    'status':'SOURCE_STAGE_INCOMPLETE','source_validation_issues':[missing],
                    'call_trace':['W8.AssetSourceProducer:original_member_bootstrap',
                        'W5.prepare_input','W8.deployment_c7_sources.member_scope_preflight'],
                    'independent_member_stock_components_already_computed':True,
                    'no_financial_engine_or_ledger_claimed':True},
                    'source_metadata':{'client_id':req['client_id'],'run_id':run,
                        'source_db_sha256':snapshot['source_sha256']}}
        spec=importlib.util.spec_from_file_location('asset_source_market',HERE/'on_demand_market_observations.py')
        market=importlib.util.module_from_spec(spec);spec.loader.exec_module(market)
        holdings=project_official_holdings(snapshot,evaluation_at=when)
        if broker_view is not None:
            from broker_snapshot_source import project_holdings as broker_holdings
            holdings=broker_holdings(holdings,prepared.payload['positions'],broker_view)
        advisory_candidates = None
        if not equity_only:
            from bond_advisory import policy as bond_advisory_policy,candidates as bond_candidates
            advisory_candidates=bond_candidates(self.root) if bond_advisory_policy(req,ctx) else None
        market_arguments=dict(snapshot=snapshot,targets=[],macro=macro,repo_root=self.root,
            evaluation_at=when,official_holdings=holdings,
            alternative_source_dir=self.alternative_source_dir,formal_rule_source=self.class_source,
            approved_rule_profile=self.approved_rule_profile,
            # Both entry modes retain the independent analysis first. Only
            # qualified evidence may enter the later deployment assembler.
            allow_independent_close_analysis=True,
            approved_target=req.get('confirmed_target'),
            bond_advisory_candidates=advisory_candidates,
            verified_asset_types={symbol:classification(symbol,self.class_source,proof,
                evaluation_at=req['evaluation_at'] if symbol == 'AVGV' else None)['asset_type']
                for symbol,proof in self.product_sources.items()})
        registered_market = None
        if equity_only:
            market_arguments['equity_symbol'] = self.symbol
            source_inputs = self.family_c7_assembly_inputs or {}
            binding = source_inputs.get('public_history_source_binding') or {}
            london_source = source_inputs.get('current_london_daily_source')
            if source_inputs.get('v70_safety_sources') is not None:
                ctx['v70_safety_sources'] = deepcopy(source_inputs['v70_safety_sources'])
            source = binding.get('source_descriptors',{}).get('market_acquisition')
            if source is not None:
                from historical_source_qualification import read_market,technical_market
                history = read_market(source,self.symbol,when)
                if history.get('current_history'):
                    instrument = found[0]['source_instrument']
                    if instrument.get('quote_currency') != history['current_history']['currency']:
                        raise PermissionError('MEMBER_CURRENT_HISTORY_PREPARED_CURRENCY_MISMATCH')
                    registered_market = technical_market(history,evaluation_at=when,repo_root=self.root,
                        profile=self.approved_rule_profile,is_etf=instrument.get('instrument_type')=='ETF',
                        formal_rule_source=self.class_source)
                    ctx['current_technical_history_source'] = deepcopy(source)
            if london_source is not None:
                from member_market_source import read_market as read_member_market
                instrument = found[0]['source_instrument']
                if registered_market is not None or instrument.get('quote_currency') != london_source['currency']:
                    raise PermissionError('MEMBER_CURRENT_LONDON_TECHNICAL_SOURCE_SCOPE')
                registered_market = read_member_market(london_source,symbol=self.symbol,evaluation_at=when,
                    repo_root=self.root,profile=self.approved_rule_profile,is_etf=instrument.get('instrument_type')=='ETF')
                if not registered_market.get('london_current_history'):
                    raise PermissionError('MEMBER_CURRENT_LONDON_TECHNICAL_SOURCE_REQUIRED')
                ctx['current_london_daily_source'] = deepcopy(london_source)
            if registered_market is not None:
                market_arguments['registered_market'] = registered_market
                ctx.pop('qualified_equity_source_manifest',None)
                req.pop('qualified_equity_source_digest',None)
        listed_source = (self.family_c7_assembly_inputs or {}).get('member_history_source')
        if listed_source is not None:
            from member_market_source import listed_technical_market
            if registered_market is not None:
                raise ValueError('MEMBER_FINANCIAL_MARKET_SOURCE_CONFLICT')
            market_arguments['registered_market'] = listed_technical_market(
                listed_source, found[0]['source_instrument'], self.symbol, when, self.root, self.approved_rule_profile)
            ctx['member_listed_history_source'] = deepcopy(listed_source)
        cache=self.observation_cache if self.run_binding is not None else None
        if cache is not None:
            from same_run_market_cache import SameRunMarketCache
            if not isinstance(cache,SameRunMarketCache):raise TypeError('MEMBER_MARKET_CACHE_INTERNAL_INSTANCE_REQUIRED')
            observations=cache.build(market.build_member_market_observations,market_arguments)
        else:observations=market.build_member_market_observations(**market_arguments)
        if not equity_only:
            from v75_market_supplement import read as read_bond_supplement,apply as apply_bond_supplement
            supplement=read_bond_supplement(self.bond_market_supplement_source,when)
            from v75_macro_inputs import read as read_v75_macro_inputs,apply as apply_v75_macro_inputs
            macro_inputs=read_v75_macro_inputs(self.v75_macro_source_manifest,when)
            amendment=(macro_inputs or {}).get('usd_pred007_amendment')
            if amendment and req['owner']['currency']=='USD':
                req['expected_versions']['v75_pred007']=ctx['expected_versions']['v75_pred007']=amendment['rule_identity']['effective_predicate_version']
                ctx['v75_pred007_source']=deepcopy(amendment['metrics']['amendment_source'])
                ctx['v75_pred007_legacy_candidates']=deepcopy(amendment['metrics']['legacy_candidates'])
                req['v75_pred007_source_digest']=amendment['source_digest']
            observations=apply_v75_macro_inputs(observations,macro_inputs,evaluation_at=when,repo_root=self.root,macro=req['macro_snapshot'])
            observations=apply_bond_supplement(observations,supplement,evaluation_at=when,repo_root=self.root)
        from qualified_equity_inputs import read as read_equities,apply as apply_equities
        equities=read_equities(None if registered_market is not None else self.qualified_equity_source_manifest,when,self.root,
            symbol=self.symbol if equity_only else None)
        observations=apply_equities(observations,equities,req,self.root,self.class_source,self.approved_rule_profile,
            prepared.payload['positions'])
        from new_investment_scenario import build_plan,apply_plan,wire_number
        investment=build_plan(snapshot,req['owner'],self.new_investment_policy)
        from v70_tactical_input import calculate
        if self.fx_observation and self.fx_observation['as_of']>when[:10]:raise ValueError('FUTURE_FX_SOURCE')
        budget_options={'feed_source':self.verified_macro_feed_source} if self.verified_macro_feed_source is not None else {}
        tactical=calculate(self.root,req,getattr(self,'v70_strategic_policy',None),self.fx_observation,**budget_options)
        # A branches before constructing or loading any deployment adapter.
        # It retains original source/owner checks but needs no new-money plan.
        from holdings_analysis import build_analysis_report
        analysis=build_analysis_report(self,req,ctx,prepared,holdings,observations,trial,investment=investment,tactical=tactical,fx_observation=self.fx_observation,
            equity_only=equity_only)
        if equity_only:
            from holdings_analysis import HoldingsAnalysisRunner
            HoldingsAnalysisRunner(context=ctx,report=analysis).analyze(req)
            row=analysis['analysis_result']['positions'][0]
            funding=(analysis.get('native_funding_advice') or {}).get('items',{}).get(row['instrument_id'],{})
            missing_equity=(equities or {}).get('missing_items',{}).get(self.symbol)
            source_issues=[{'code':missing_equity,'field_path':'qualified_equity_inputs.'+self.symbol}] if missing_equity else []
            rejected=(row.get('market') or {}).get('qualified_equity_source_rejection')
            if rejected:source_issues.append({'code':rejected['code'],
                'field_path':'qualified_equity_inputs.'+self.symbol,'original_source_rejection':deepcopy(rejected)})
            from family_c7_source_assembly import assemble_original_producers
            assembly=assemble_original_producers(self,req,ctx,prepared,trial)
            if self.flow=='V82_FINANCIAL' and self.owner_qqq_rule is not None:
                from v75_macro_inputs import read as interest_background
                background=interest_background(self.v75_macro_source_manifest,when,
                    stock_owner_scope={'descriptor':owner_descriptor,'request':req})
                from owner_qqq_financial import calculate as scoped_financial
                financial=scoped_financial(self.root,req,ctx,analysis,self.owner_qqq_rule)
                return {'request':req,'trusted_context':ctx,'source_production':{
                    'status':financial['status'],'analysis_report':analysis,'family_scope_assembly':assembly,
                    'owner_scoped_financial_result':financial,'interest_background':background,
                    'source_validation_issues':[{'code':'OWNER_QQQ_FINANCIAL_INPUT_REQUIRED',
                        'field_path':item['field'],'original_issue':item} for item in financial['missing_inputs']],
                    'call_trace':['W8.AssetSourceProducer:V82_ANALYSIS',*analysis['call_trace'],*financial['call_trace']],
                    'full_native_family_pipeline_claimed':False}}
            if self.flow=='V82_FINANCIAL':
                return self.continue_financial(snapshot,payload,req,ctx,analysis,assembly,
                    source_issues+row['issues']+funding.get('issues',[]))
            return {'request':req,'trusted_context':ctx,'source_production':{
                'status':'V82_STOCK_ANALYSIS_RETURNED',
                'analysis_report':analysis,
                'family_scope_assembly':assembly,
                'source_validation_issues':source_issues+row['issues']+funding.get('issues',[])+assembly['issues'],
                'call_trace':['W8.AssetSourceProducer:V82_ANALYSIS',*row['call_trace'],*funding.get('call_trace',[]),*assembly['call_trace']],
                'no_financial_engine_or_ledger_claimed':True}}
        if self.flow=='HOLDINGS_ANALYSIS':
            report=analysis
            return {'request':req,'trusted_context':ctx,'analysis_report':report,
                'source_metadata':{'client_id':req['client_id'],'run_id':run,
                    'source_db_sha256':snapshot['source_sha256']}}
        from deployment_component_sources import build as reuse_deployment_components
        stitched=reuse_deployment_components(self,req,ctx,analysis,prepared,holdings,trial,
            observations,investment,asset_class,held)
        if stitched is not None:
            if 'dispatch_native_sources' in stitched:
                sources=stitched['dispatch_native_sources']
                return {'request':req,'trusted_context':ctx,'native_sources':sources,
                    'source_metadata':{'client_id':req['client_id'],'run_id':run,
                        'source_db_sha256':snapshot['source_sha256'],
                        'market_data_provenance':'SOURCE_BACKED','market_verification':True,
                        'market_as_of':req['macro_snapshot']['payload']['asOf']}}
            return {'request':req,'trusted_context':ctx,'source_production':stitched,
                'source_metadata':{'client_id':req['client_id'],'run_id':run,
                    'source_db_sha256':snapshot['source_sha256']}}
        if asset_class['primary_class']!=FORMAL_CLASSES[0]:
            raise ValueError('CLASS_SPECIFIC_NATIVE_PRODUCER_REQUIRED')
        observed=next((r for r in observations['assets'] if r['symbol']==self.symbol),None)
        report={'schema_version':'Family.W8.NativeSourceProduction.v1','client_id':req['client_id'],
            'run_id':run,'owner':deepcopy(req['owner']),'source_db_sha256':snapshot['source_sha256'],
            'request_digest':digest(req),'focus_symbol':self.symbol,'classification':asset_class,
            'prepared_account_positions':deepcopy(prepared.payload['positions']),
            'full_household_sources':holdings,'cash_trial':trial,'market_observations':observations,
            'call_trace':['W8.menu04.source_producer','W5.prepare_input','W5.project_official_holdings'],
            'native_inputs':{},'native_outputs':{},'mentor':None,'complete_native_bundle':False,
            'full_native_mentor_reached':False,'trade_authorization':'NONE','new_investment_scenario':investment}
        report['analysis_mode']='CASH_ZERO_SIMULATION'
        report['holdings_analysis']=analysis
        analyzed=next((r for r in analysis['analysis_result']['positions'] if r['symbol']==self.symbol),None)
        if analyzed and analyzed.get('core_observation'):
            report['native_outputs']['v82_core_observation']=deepcopy(analyzed['core_observation'])
            report['call_trace'].extend(analyzed['call_trace'])
        owner={'funding_domain':'US_BROKER','broker':req['owner']['broker'],'account':req['owner']['account']}
        ref='DB:'+snapshot['source_sha256'];target=req['confirmed_target']['payload'];draft=target['draft']
        v70_id='V70-SOURCE-INPUT-'+macro['digest'][:24]
        v70={'run_id':run,'source_namespace':'V70.RUNTIME_CONTEXT','upstream_v70_snapshot_id':v70_id,
            'snapshot_as_of':macro['asOf'],'data_as_of':{'macro':macro['asOf']},'source_reference_ids':[ref],
            'payload':{'run_id':run,'stock_tactical_amount':(tactical or {}).get('native_currency_amounts',{}).get('stock') if (tactical or {}).get('native_currency_amounts') else None,'bond_tactical_amount':(tactical or {}).get('native_currency_amounts',{}).get('bond') if (tactical or {}).get('native_currency_amounts') else None,
                'v70_original_dry_powder_amount':(tactical or {}).get('native_currency_amounts',{}).get('dry_powder') if (tactical or {}).get('native_currency_amounts') else None,
                'value_state':'KNOWN' if (tactical or {}).get('native_currency_amounts') else 'UNKNOWN','data_quality':'FALLBACK_USED' if tactical else 'UNKNOWN',
                'original_currency_tactical_result':tactical,
                'issue_codes':([tactical['native_currency_issue']] if tactical and tactical['native_currency_issue'] else [] if tactical else ['V70_MONETARY_SOURCE_NOT_PRODUCED'])}}
        # Available cash is zero in this run when it was absent. No positive
        # budget is inferred from a total balance or an unverified settlement.
        available=Decimal(settlement['net_available'] if settlement else trial['decimal_values']['available'])
        budget='0' if available==0 else None
        legs={leg:{'amount':budget,'currency':req['owner']['currency'],'cash_basis':'AVAILABLE',
                   'owner':deepcopy(owner)} for leg in ('equity','bond')}
        from current_analysis_delivery import source_target_in_currency
        final={'allocation_id':draft['allocation_id'],'authorization_reference':draft['allocation_id'],
            'confirmation_proof':{k:target['confirmation_evidence'][k] for k in ('confirmed_at','confirmed_by')},
            'payload':{'instrument_targets':{r['instrument_id']:{'project_target_position':
                (source_target_in_currency(r['target_amount'],req['owner']['currency'],self.fx_observation) or {}).get('amount')}
                for r in draft['target_lines']}}}
        if self.symbol not in final['payload']['instrument_targets']:
            # Target absence is not changed into a guessed monetary zero.
            final['payload']['instrument_targets'][self.symbol]={'project_target_position':None}
        w3=load_c_module(self.root,3);w4=load_c_module(self.root,4)
        envelope={'contract_name':w3.WORK2_ENVELOPE_NAME,'contract_version':w3.WORK2_ENVELOPE_VERSION,
            'baseline_id':w3.BASELINE_ID,'run_id':run,'owner':owner,'currency':req['owner']['currency'],
            'settlement':{'cash_basis':'AVAILABLE','cash_state':trial.get('verified_cash_state',trial['cash_state']),
                'source_status':settlement['settlement_status'] if settlement else 'TRIAL_MISSING_CASH_ZERO'},'final_target':final,
            'remaining_target_gap':{'v82':{'mode':'V82_EXISTING_RUNTIME_DERIVED','payload':{'source_owned':True,'asset':self.symbol}},
                'v75':{'mode':'V75_EXISTING_EXPLICIT_GAP','payload':{'remaining_target_gap_amount':None}}},
            'executable_budget':legs,'temporal':{'as_of':when,'data_as_of':{'W1':req['client_snapshot']['as_of'],'V70':macro['asOf']}},
            'versions':{'rule':req['expected_versions'],'data':{'W1':snapshot['source_sha256']},'schema':{'Family':'W5.request.v1'}},
            'lineage':{'source_reference_ids':[ref],'upstream_snapshot_ids':{'v70':v70_id,'c7':None}},
            'reason_status':{'source_reason_codes':{'C7':['C7_SOURCE_NOT_PRODUCED']},
                'source_status_codes':{'C7':'UNKNOWN'},'integration_diagnostics':[]},
            'sgov_boundary':{'v70_original_dry_powder':{'amount':None,'weight':None,'source_status':'UNKNOWN'},
                'sgov_bond_bucket_amount':None,'sgov_dry_powder_bucket_amount':None,
                'v75_undeployed_to_sgov':None,'v82_undeployed_to_sgov':None,'roles_kept_separate':True,
                'v82_access_forbidden':True,'v82_raw_equity_budget_auto_route_forbidden':True,
                'final_aggregate_computed_in_work2':False,'physical_subledger_out_of_scope':True}}
        shared={'run_id':run,'source_namespace':'LOOP2.SHARED_DECISION_CONTEXT','context_id':'CTX-'+run,
            'context_version':'Family.W8.RawSource.v1','as_of':when,'data_as_of':{'macro':macro['asOf']},
            'payload':{'macro':deepcopy(macro['payload']),'full_client_snapshot':deepcopy(snapshot),
                       'cash_trial':deepcopy(trial),'market_observations':observations},
            'source_reference_ids':[ref],'versions':{'source_db':snapshot['source_sha256']}}
        native_request={'contract_name':w3.INPUT_CONTRACT_NAME,'contract_version':w3.INPUT_CONTRACT_VERSION,
            'baseline_id':w3.BASELINE_ID,'run_id':run,'work2_envelope':envelope,
            'client_state_context':{'run_id':run,'source_namespace':'C.CLIENT_STATE',
                'payload':{'client_id':req['client_id'],'portfolio_id':req['owner']['account'],
                           'full_client_snapshot':deepcopy(snapshot)},'data_as_of':req['client_snapshot']['as_of'],
                'source_reference_ids':[ref]},'v70_runtime_context':v70,'shared_decision_context':shared}
        report['approved_target_original_currency']=deepcopy(draft['target_lines'])
        report['native_inputs']['work3']=deepcopy(native_request)
        function='C8C9.Work3.build_context_handoff'
        contexts=[]
        try:
            report['call_trace'].append(function)
            handoff=w3.build_context_handoff(native_request)
            report['native_outputs']['work3']=handoff
            contexts,cash_sources=self.funding_contexts(snapshot,owner,trial,run,ref,evaluation_at=req['evaluation_at'])
            report['cash_by_domain']=cash_sources
            contexts=apply_plan(contexts,investment,settled_cash_owner=req['owner'] if settlement and available > 0 else None)
            c7={'contract_name':'LivingWaterAI.C.Work7.FundingContext','contract_version':('C-W7-FUND-v1.1.0-ABSENT' if any(c.get('account_presence')=='OWNER_CONFIRMED_ABSENT' for c in contexts) else 'C-W7-FUND-v1.0.0'),
                'run_id':run,'base_currency':req['owner']['currency'],'bank_cash_scope':'OUT_OF_SCOPE',
                # Contribution scenario is separate from preserved cash balances.
                'total_new_investment_amount':wire_number(investment['total_new_investment_amount']),
                'contexts':contexts,'source_reference_ids':[ref]}
            stock={'contract_name':w4.INPUT_CONTRACT_NAME,'contract_version':w4.INPUT_CONTRACT_VERSION,
                'baseline_id':w4.BASELINE_ID,'run_id':run,'work3_handoff':handoff,'c7_funding_context':c7,
                'asset_context':{'asset':{'asset_id':self.symbol,'asset_type':asset_class['asset_type'],
                    'asset_grade':asset_class['asset_grade'],'portfolio_role':'UNKNOWN'},
                    'client_project_version':str(draft.get('original_allocation_version',req['expected_versions']['target'])),
                    'project_target_pointer':'/instrument_targets/'+self.symbol+'/project_target_position',
                    'confirmed_position_snapshot':{'quantity':held['quantity'],'source':'BROKER'}}}
            report['native_inputs']['stock_request']=stock
            function='C8C9.Work4.build_v82_runtime_input';report['call_trace'].append(function)
            report['native_outputs']['work4']=w4.build_v82_runtime_input(stock)
            from livingwater_v82_runtime.validation import validate_and_bind_funding
            function='V82.validate_and_bind_funding';report['call_trace'].append(function)
            bound=validate_and_bind_funding(report['native_outputs']['work4']['v82_runtime_input'])
            report['native_outputs']['funding_binding']=str(bound)
        except ValueError as error:
            report['status']='BLOCKED_BY_ORIGINAL_ADAPTER'
            report['first_failure']={'function':function,'code':(error.issues[0].code if getattr(error,'issues',None) else getattr(error,'code',type(error).__name__)),
                'raw_error':str(error),'detail':getattr(error,'detail',str(error)),
                'field_path':native_error_path(error)}
        else:
            report['status']='SOURCE_STAGE_INCOMPLETE'
            report['first_failure']={'function':'W8.AssetSourceProducer','code':'DOWNSTREAM_NATIVE_SOURCES_REQUIRED',
                'field_path':'native_bundle','raw_error':'Remaining native source contracts have not been produced'}
        report['source_inventory']={
            'holdings':'MAPPED_FROM_ACCEPTED_SEALED_SOURCE',
            'classification':'MAPPED_FROM_FORMAL_ELEVEN_CLASSES',
            'cash':'FORMAL_VALUES_PLUS_EXPLICIT_CASH_ONLY_ZERO_TRIAL',
            'work3_handoff':'ORIGINAL_BUILDER_EXECUTED' if 'work3' in report['native_outputs'] else 'NATIVE_BUILDER_REJECTED',
            'stock_request':'PRODUCED_AND_PASSED_TO_ORIGINAL_WORK4' if 'stock_request' in report['native_inputs'] else 'UPSTREAM_REJECTED',
            'bond_request':'NOT_PRODUCED_IN_FIRST_ASSET_SOURCE_STAGE',
            'stock_evidence':'ORIGINAL_CORE_OBSERVATIONS_ONLY__FORMAL_METADATA_AND_FUNDAMENTALS_UNRESOLVED',
            'producer_contract':'FORMAL_DEPLOYMENT_ATTESTATION_NOT_PRODUCED',
            'stock_source_fields':'FORMAL_49_FIELD_ASSEMBLY_NOT_REACHED',
            'bond_evidence':'OBSERVATIONS_AVAILABLE__COMPLETE_NATIVE_BOND_EVIDENCE_NOT_PRODUCED',
            'asset_framework':'C7_NATIVE_FUNDING_CONTEXT_NOT_READY',
            'physical_sgov':'SOURCE_QUANTITY_PRESERVED__NATIVE_ROLE_RECONCILIATION_NOT_REACHED'}
        if 'stock_request' in report['native_inputs']:
            report['funding_domain_diagnosis']={
                'native_required_domains':['TW_LOCAL_BROKER','TW_SUB_BROKERAGE','US_BROKER'],
                'native_context_count':len(c7['contexts']),
                'verified_context_domains':[r['domain'] for r in c7['contexts']],
                'original_member_accounts':deepcopy(snapshot['tables']['portfolio_account']),
                'original_broker_links':deepcopy(snapshot['tables'].get('account_broker_link',[])),
                'original_funding_domains':deepcopy(snapshot['tables'].get('funding_domain',[])),
                'unused_domain_representation_in_original_schema':None,
                'funding_contract_version':c7['contract_version'],
                'owner_confirmed_absent_domains':[r['domain'] for r in contexts if r.get('account_presence')=='OWNER_CONFIRMED_ABSENT'],
                'invented_accounts':False,'base_contract_schema_modified':False}
        missing_identity=[f'/c7_funding_context/contexts/{i}/{field}'
            for i,row in enumerate(contexts) for field in ('broker','account') if row.get(field) is None and row.get('account_presence')!='OWNER_CONFIRMED_ABSENT']
        report['issues']=[{'code':'CONTRACT_SCOPE_UNSUPPORTED','stage':'NATIVE_INPUT_READY',
            'field_path':path,'source_id':ref,'producer':'W8.AssetSourceProducer.funding_contexts',
            'missing_reason':'Required native domain identity is absent; original schema has no unused-domain representation',
            'remediation':'Provide an approved identity mapping or a versioned unused-domain contract; do not invent an account',
            'retryable':False,'evidence_ref':'funding_domain_diagnosis'} for path in missing_identity]
        report['issues'] += [{'code':'NATIVE_INPUT_MAPPING_REQUIRED','stage':'NATIVE_INPUT_READY',
            'field_path':path,'source_id':ref,'producer':'W8.AssetSourceProducer.funding_contexts',
            'missing_reason':'Cash authorization does not establish an investment pool',
            'remediation':'Map the existing approved funding evaluation and assignment; retain unknown if absent',
            'retryable':False,'evidence_ref':'native_inputs.stock_request.c7_funding_context'}
            for path in ['/c7_funding_context/total_new_investment_amount']+
            [f'/c7_funding_context/contexts/{i}/bucket_new_investment_amount' for i in range(len(contexts))]
            if (path.endswith('total_new_investment_amount') and investment['total_new_investment_amount'] is None)
            or any(path==f'/c7_funding_context/contexts/{i}/bucket_new_investment_amount' and row.get('bucket_new_investment_amount') is None for i,row in enumerate(contexts))]
        report['mode']='CASH_ZERO_SIMULATION'
        report['source_data_provenance']='SOURCE_BACKED'
        report['effective_input_provenance']='CASH_ZERO_SIMULATION'
        report['stage_status']={'SOURCE_LOADING':'COMPLETED','SOURCE_READY':'COMPLETED',
            'MAPPING_READY':'PARTIAL','NATIVE_INPUT_READY':'BLOCKED',
            'NATIVE_COMPLETE':'NOT_REACHED','MENTOR_READY':'NOT_REACHED'}
        report['coverage']=[{'position_identity':deepcopy(row['owner']) if 'owner' in row else deepcopy(req['owner']),
            'instrument_id':row['instrument_key'],'source_instrument':deepcopy(row['source_instrument']),
            'status':'BLOCKED','native_complete':False,'mentor_ready':False,
            'reason':'TRACED_NATIVE_CONTRACT_REJECTION' if row['source_instrument'].get('ticker')==self.symbol
                else 'NOT_RUN__SHARED_REQUIRED_FUNDING_CONTEXT_UNRESOLVED'}
            for row in prepared.payload['positions']]
        report['coverage_scope']='ACCEPTED_SELECTED_IB_ACCOUNT__NOT_ALL_HOUSEHOLD_ASSETS'
        report['manifest']=self.source_manifest(report,req,held,ref)
        report['manifest_digest']=digest(report['manifest'])
        report['readable_analysis']={'symbol':self.symbol,'classification':asset_class['primary_class'],
            'framework':asset_class['primary_framework'],'source_quantity':held['quantity'],
            'asset_type':asset_class['asset_type'],'asset_grade':asset_class['asset_grade'],
            'observed_close':observed['observed_close'] if observed else None,
            'price_observation_date':observed['observed_date'] if observed else None,
            'price_scope':'CACHED_CLOSE_OBSERVATION__NOT_FULL_FORMAL_MARKET_ATTESTATION',
            'original_core_state':report['native_outputs'].get('v82_core_observation',{}).get('result'),
            'cash_assumption':trial['label'],'native_deployment_completed':False,
            'native_work9_mentor_completed':False,'first_blocker':report['first_failure']}
        core=report['readable_analysis']['original_core_state'] or {}
        permission=core.get('permission',{})
        report['analysis_summary']=(f"{self.symbol}｜{asset_class['primary_class']}；主框架：{asset_class['primary_framework']}。"
            f"本人帳戶來源持倉 {held['quantity']} 股。"
            +(f"快取收盤觀測 {observed['observed_close']}（{observed['observed_date']}）；正式行情證明未齊。" if observed else '尚無可用的同標的價格觀測。')
            +f"原 V82 Core：估值 {core.get('valuation',{}).get('level','UNKNOWN')}，"
            f"基本面 {core.get('fundamentals',{}).get('context','UNKNOWN')}，"
            f"新增買單允許={permission.get('new_buy_order_permission','UNKNOWN')}，"
            f"原因={','.join(permission.get('reason_codes',[]))}。"
            f"{trial['label']}；正式現金紀錄未變更。"
            f"原生部署與 Work9 Mentor 尚未完成；第一阻塞為 {report['first_failure']['function']}："
            f"{report['first_failure']['raw_error']}。")
        report['report_digest']=digest(report)
        return {'request':req,'trusted_context':ctx,'source_production':report,
            'source_metadata':{'client_id':req['client_id'],'run_id':run,'source_db_sha256':snapshot['source_sha256']}}

    def source_manifest(self, report, request, held, source_id):
        """Field-level source records and honest gaps for the first slice."""
        records=[]
        def add(path,field,reader,transform,value,status='SOURCE_BACKED',source=source_id,
                source_hash=None,observed_at=None):
            records.append({'field_path':path,'source_id':source,'source_field':field,
                'reader':reader,'producer':'W8.AssetSourceProducer','builder':
                    'C8C9.Work4.build_v82_runtime_input' if path.startswith('stock_request') else None,
                'transform':transform,'source_hash':source_hash or report['source_db_sha256'],
                'observed_at':observed_at,'available_at':None,
                'evidence_status':status,'output_digest':digest(value)})
        add('stock_request.asset_context.confirmed_position_snapshot.quantity',
            'prepared.positions[source_instrument.ticker='+self.symbol+'].quantity',
            'W5.prepare_input','PRESERVE_ORIGINAL_PRECISION',held['quantity'])
        for name in ('asset_type','asset_grade'):
            add('stock_request.asset_context.asset.'+name,'V82 Canonical Asset Grade §2.1.1 + issuer structure',
                'W8.classification','FORMAL_MAPPING_WITH_ISSUER_EVIDENCE',report['classification'][name],
                'DERIVED',self.class_source['source_reference'],self.class_source['sha256'])
        for domain,trial in report.get('cash_by_domain',{}).items():
            for name in ('total','available','unsettled','reserved'):
                assumption=next((a for a in trial['assumptions'] if a['field_path']=='cash_state.'+name),None)
                add('c7_funding_context.'+domain+'.brokerage_cash_state.'+name,
                    trial['formal_sources'].get(name,assumption),'W8.cash_trial',
                    'AUTHORIZED_MISSING_CASH_ZERO' if assumption else 'PRESERVE_SOURCE_CASH',
                    trial['decimal_values'][name], 'AUTHORIZED_ASSUMPTION' if assumption else 'SOURCE_BACKED')
        for issue in report['issues']:
            add(issue['field_path'],None,'W5 snapshot / original C7 schema',
                'NO_VALUE_INVENTED',None,'UNAVAILABLE')
        for section,state in report['source_inventory'].items():
            if section in ('stock_request','bond_request','stock_evidence','producer_contract','stock_source_fields',
                           'bond_evidence','asset_framework','physical_sgov'):
                value=report.get('native_sources',{}).get('native_bundle',{}).get(section)
                add('native_sources.native_bundle.'+section,None,'W8.AssetSourceProducer',state,value,
                    'SOURCE_BACKED' if value is not None else 'UNAVAILABLE')
        for section,state in report.get('context_source_inventory',{}).items():
            value=report.get('native_sources',{}).get('trusted_context',{}).get(section)
            add('native_sources.trusted_context.'+section,None,'W8.deployment_context_sources',state,value,
                'SOURCE_BACKED' if value is not None else 'UNAVAILABLE')
        return records

    def funding_contexts(self, snapshot, selected_owner, selected_trial, run, ref, *, evaluation_at):
        """Map all three required domains, retaining missing identity as null.

        The extra slots are schema domains, not fabricated broker accounts.
        Missing cash uses the explicit trial policy; missing broker/account never
        becomes a made-up identifier. Original validation remains authoritative.
        """
        contexts=[];cash_sources={}
        accounts=snapshot['tables']['portfolio_account']
        presence=getattr(self,'account_presence_policy',None)
        if presence is not None and (presence.get('schema_version')!='Family.W8.AccountPresencePolicy.v1'
                or presence.get('client_id')!=snapshot['client_id']):
            raise PermissionError('ACCOUNT_PRESENCE_POLICY_CLIENT_MISMATCH')
        for domain in ('TW_LOCAL_BROKER','TW_SUB_BROKERAGE','US_BROKER'):
            source=(presence or {}).get('absent_domains',{}).get(domain)
            if source:
                if domain==selected_owner['funding_domain']:raise PermissionError('SELECTED_ACCOUNT_CANNOT_BE_ABSENT')
                family_owner={'client_id':snapshot['client_id'],'account':None,'broker':None,'currency':selected_trial['currency']}
                values={k:'0' for k in ('total','available','unsettled','reserved')}
                scenario=build_cash_overlay(values,snapshot=snapshot,owner=family_owner,authorization=self.policy,run_id=run)
                cash_sources[domain]={'owner':family_owner,'currency':selected_trial['currency'],'decimal_values':values,
                    'cash_state':{k:0 for k in values},'formal_sources':{k:{'account_presence':'OWNER_CONFIRMED_ABSENT','source_reference':source} for k in values},
                    'assumptions':[],'scenario':scenario,'issues':[],'label':'Owner已確認無此類帳戶'}
                contexts.append({'domain':domain,'broker':None,'account':None,
                    'account_presence':'OWNER_CONFIRMED_ABSENT','account_presence_source':source,
                    'bucket_new_investment_amount':0,'brokerage_cash_state':{k:0 for k in values},
                    'executable_budget':{leg:{'amount':0,'cash_basis':'AVAILABLE','source_domain':domain,
                        'source_broker':None,'source_account':None} for leg in ('equity','bond')},
                    'source_reference_ids':[ref,source]})
                continue
            if domain==selected_owner['funding_domain']:
                owner=selected_owner;trial=selected_trial
            else:
                candidates=[]
                if domain=='TW_LOCAL_BROKER':
                    candidates=[r for r in accounts if r['account_key']!=selected_owner['account']
                        and any(label in r.get('account_label','') for label in
                            ('Taiwan broker','Cathay Securities','台股持倉帳戶'))]
                if len(candidates)>1:raise ValueError('FUNDING_DOMAIN_ACCOUNT_AMBIGUOUS')
                account=candidates[0]['account_key'] if candidates else None
                links=[r for r in snapshot['tables'].get('account_broker_link',[]) if r.get('account_key')==account]
                # The already-recorded broker *category label* is retained for
                # analysis when an external broker identifier was not supplied.
                # It is not represented as a newly discovered brokerage name.
                broker=(links[0]['broker_key'] if len(links)==1 else
                    candidates[0].get('account_label') if candidates else None)
                owner={'funding_domain':domain,'broker':broker,'account':account}
                # No nonzero currency conversion is introduced for another
                # account. Its currently missing cash is zero in this trial.
                family_owner={'client_id':snapshot['client_id'],'account':account,'broker':broker,
                    'currency':'TWD' if domain=='TW_LOCAL_BROKER' else selected_trial['currency']}
                trial=cash_trial(snapshot,family_owner,self.policy,evaluation_at=evaluation_at,db_path=self.db_path,run_id=run)
                if trial['issues']:
                    raise ValueError(trial['issues'][0]['code']+':'+trial['issues'][0]['field_path'])
                if family_owner['currency']!=selected_trial['currency'] and any(
                        Decimal(v)!=0 for v in trial['decimal_values'].values()):
                    raise ValueError('NONZERO_OTHER_ACCOUNT_CASH_FX_SOURCE_REQUIRED')
            proof = trial.get('confirmed_net_settlement')
            available = Decimal(proof['net_available'] if proof else trial['decimal_values']['available'])
            amount=0.0 if available==0 else None
            contexts.append({'domain':domain,'broker':owner['broker'],'account':owner['account'],
                'bucket_new_investment_amount':None,'brokerage_cash_state':trial.get('verified_cash_state',trial['cash_state']),
                'executable_budget':{leg:{'amount':amount,'cash_basis':'AVAILABLE','source_domain':domain,
                    'source_broker':owner['broker'],'source_account':owner['account']} for leg in ('equity','bond')},
                'source_reference_ids':[ref]})
            cash_sources[domain]=trial
        return contexts,cash_sources

    def core_observation(self, observed, **kwargs):
        if getattr(self,'owner_qqq_rule',None) is not None and observed.get('symbol')=='QQQ':
            kwargs['owner_qqq_rule']=self.owner_qqq_rule
        return native_core_observation(self.root, observed, **kwargs)


def native_core_observation(root, observed, *, valuation_metrics=None, broad_etf=True,fundamental_fields=None,valuation_waterfall=None,qualified_core_source=None,valuation_profile=None,macro_observations=None,owner_qqq_rule=None):
    from core_analysis_inputs import GLOBAL_ETF_WATERFALL,valuation_path_audit,unresolved_core_contracts
    path=Path(root)/'系統工程/股票V80/正式Runtime/v82_runtime_greenfield/src'
    if str(path) not in sys.path:sys.path.insert(0,str(path))
    from livingwater_v82_runtime.core_rules import evaluate_core_rule_state,EvidenceFact
    from livingwater_v82_runtime.enums import PredicateTruth,RequirementLevel,DataQuality,Freshness,PitStatus
    from technical_source_bridge import predicate_votes
    groups={k:[PredicateTruth(value) for value in predicate_votes(values)]
            for k,values in observed['observed_named_signals'].items()}
    from v82_core_source import arguments as core_source_arguments
    supplied,resolved=core_source_arguments(qualified_core_source,broad_etf=broad_etf)
    gaps=unresolved_core_contracts(observed,broad_etf)
    if owner_qqq_rule is not None:
        if owner_qqq_rule.get('asset_id')!='QQQ' or observed.get('symbol')!='QQQ':
            raise PermissionError('OWNER_QQQ_CORE_SCOPE_MISMATCH')
        gaps=[g for g in gaps if g['field_path']!='safety.etf_structure']
    gaps=[g for g in gaps if g['field_path'] not in resolved]
    if valuation_waterfall==[]:
        gaps.append({'field_path':'valuation.product_specific_waterfall','kind':'DEFINITION_OR_PRODUCER_UNRESOLVED',
            'reason':'Asset-specific valuation_class producer is not connected; no global ETF valuation fallback is used',
            'sot_section':'V82.md §32.6 / §32.6A product-specific routing'})
    safety=[EvidenceFact(name=g['field_path'],value='UNKNOWN',
            requirement=RequirementLevel.SAFETY_REQUIRED,data_quality=DataQuality.UNKNOWN,
            freshness=Freshness.UNKNOWN,pit_status=PitStatus.UNVERIFIABLE,
            source_reference=observed['source_path']) for g in gaps if g['field_path'].startswith('safety.')]
    arguments={'valuation_metrics':valuation_metrics or [],'valuation_waterfall':list(GLOBAL_ETF_WATERFALL if valuation_waterfall is None else valuation_waterfall),
        'fundamental_fields':fundamental_fields or [],'safety_facts':safety,
        **groups,'hard_gate_predicates':[PredicateTruth.UNKNOWN],
        'theses':[] if broad_etf else [{'state':'UNKNOWN'}],
        'structural_confirmation':PredicateTruth.UNKNOWN,'ma20_ok':PredicateTruth(
            observed.get('approved_technical',{}).get('ma20_ok','UNKNOWN'))}
    # Keep every unresolved safety slot; one qualified fact cannot erase the
    # other domains. The unchanged native arbiter decides permission.
    arguments['safety_facts']+=supplied.pop('safety_facts',[])
    if 'valuation_metrics' in supplied:
        if any(r['metric_name'] not in arguments['valuation_waterfall'] for r in supplied['valuation_metrics']):
            raise PermissionError('V82_CORE_VALUATION_OUTSIDE_OWN_WATERFALL')
        bound={r['metric_name']:r for r in supplied['valuation_metrics']}
        arguments['valuation_metrics']=[r for r in arguments['valuation_metrics'] if r['metric_name'] not in bound]+supplied.pop('valuation_metrics')
    if 'fundamental_fields' in supplied:
        bound={r['field_name']:r for r in supplied['fundamental_fields']}
        arguments['fundamental_fields']=[r for r in arguments['fundamental_fields'] if r['field_name'] not in bound]+supplied.pop('fundamental_fields')
    arguments.update(supplied)
    japan_audit=None
    if (qualified_core_source or {}).get('asset_id')=='00956' and valuation_profile is None:
        raise PermissionError('JAPAN_VALUATION_APPROVED_PROFILE_REQUIRED')
    if valuation_profile is not None:
        if (not broad_etf or valuation_waterfall!=['FORWARD_PE','PB']
            or qualified_core_source is not None and qualified_core_source.get('asset_id')!='00956'):
            raise PermissionError('JAPAN_VALUATION_PROFILE_SCOPE_MISMATCH')
        from broad_product_identity import japan_valuation_inputs
        arguments['valuation_metrics'],japan_audit=japan_valuation_inputs(
            arguments['valuation_metrics'],valuation_profile,
            evaluation_at=(qualified_core_source or {}).get('evaluation_at'))
    if macro_observations is not None:
        from v70_safety_decisions import bind_core
        arguments,gaps=bind_core(arguments,gaps,macro_observations)
    result=evaluate_core_rule_state(**arguments)
    serialize=lambda value:json.loads(json.dumps(value,default=lambda x:
        asdict(x) if hasattr(x,'__dataclass_fields__') else str(x) if isinstance(x,Decimal) else x.value))
    output={'function':'V82.evaluate_core_rule_state','result':json.loads(json.dumps(asdict(result),
            default=lambda x:str(x) if isinstance(x,Decimal) else x.value)),
        'actual_inputs':serialize(arguments),'input_gaps':gaps,
        'valuation_path_audit':valuation_path_audit(arguments['valuation_metrics'],arguments['valuation_waterfall']),
        'qualified_core_source':deepcopy(qualified_core_source),
        'structural_confirmation_applicability':'INAPPLICABLE_COMPANY_THESIS' if broad_etf else 'REQUIRED',
        'scope':'ORIGINAL_CORE_OBSERVATION__NOT_DEPLOYMENT_OR_MENTOR','source_sha256':observed['source_sha256'],
        'company_thesis_scope':'INAPPLICABLE_TO_BROAD_ETF_PER_FORMAL_RULE_APPLICABILITY_MATRIX' if broad_etf else 'UNKNOWN',
        'etf_structure_safety':'UNKNOWN__RETAINED_IN_SAFETY_SUFFICIENCY'}
    if japan_audit is not None:
        output['product_valuation_audit']={'profile':deepcopy(valuation_profile),
            'metrics':japan_audit,'fund_context_not_in_multiples':{
                k:None for k in ('premium_discount','tracking_difference','fees','JPY_TWD','japan_industry_concentration')},
            'fund_context_status':'NOT_PROVIDED','trade_authorization':'NONE'}
    if macro_observations is not None:
        output['macro_safety_source_audit']=deepcopy(macro_observations)
    return output
