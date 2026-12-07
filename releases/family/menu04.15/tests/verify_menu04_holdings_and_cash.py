from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

root = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1
        else Path(__file__).resolve().parents[1])
family=root/'系統工程'/'Family'
sys.path[:0]=[str(family/'W5'), str(family/'W8')]
from broker_snapshot_source import read as read_broker
from family_input import TABLES, read_snapshot
from funding_guard import check_aggregate
from member_settled_funding import from_approved_account
from member_v82_analysis import build_report, target_source
from menu04_account_approval import read as read_approval
from native_asset_source import FORMAL_CLASSES, cash_trial

client='fam_'+'1'*32
old='2026-12-07T19:00:00+08:00'
approved='2026-12-07T19:15:00+08:00'
new='2026-12-07T19:30:00+08:00'
evaluation='2026-12-07T20:00:00+08:00'
owner=dict(client_id=client, account='TEST-IBKR', currency='USD', broker='IBKR', funding_domain='INVESTMENT')
policy={'schema_version':'Family.W8.CashTrialPolicy.v1','missing_cash_value':'0','source_reference':'SYNTHETIC'}

def database(folder):
    rows={
        'portfolio_account':[dict(client_id=client,account_key=owner['account'],account_currency='USD')],
        'portfolio_instrument':[
           dict(client_id=client,instrument_key=s,ticker=s,quote_currency='USD',instrument_type='ETF')
           for s in ('QQQ','VT')],
        'portfolio_position':[dict(client_id=client,account_key=owner['account'],instrument_key=s,
                                   as_of_utc=old,quantity_decimal='5') for s in ('QQQ','VT')],
        'cash_balance_snapshot':[dict(client_id=client,account_key=owner['account'],cash_snapshot_id='APPROVED',
           currency_code='USD',as_of_utc=approved,version=1,reported_cash_minor=80000,data_state='VERIFIED')],
        'currency_registry':[dict(currency_code='USD',minor_digits=2)],
    }
    path = folder/'test.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE family_member_identity (client_id TEXT, family_alias TEXT)')
        db.execute('INSERT INTO family_member_identity VALUES (?, ?)', (client,'TEST'))
        for table in TABLES:
            values=rows.get(table,[])
            cols=list(values[0]) if values else ['client_id']
            col_defs=[c+(' INTEGER' if c in ('version','reported_cash_minor','minor_digits') else ' TEXT') for c in cols]
            db.execute(f'CREATE TABLE {table} ({",".join(col_defs)})')
            if values:
                db.executemany(f'INSERT INTO {table} VALUES ({",".join("?" for _ in cols)})',
                    ([row[c] for c in cols] for row in values))
        db.execute('CREATE VIEW cash_available_view AS SELECT *, \'VERIFIED\' AS available_state, reported_cash_minor AS available_minor FROM cash_balance_snapshot')
    return path,read_snapshot(path,expected_client_id=client)

def file(folder,name,value):
    raw=value if isinstance(value,bytes) else json.dumps(value).encode()
    path=folder/name
    path.write_bytes(raw)
    return {'local_path':str(path),'sha256':sha256(raw).hexdigest()}

def broker_auth(folder):
    return file(folder,'auth.json',dict(client_id=client,owner=owner,
        schema_version='Family.W8.BrokerConnectionOwner.v1', scope='READ_ONLY_RECONCILIATION_AND_ADVICE',
        trade_authorization='NONE', source_reference='synthetic-auth',recorded_at=old))

def request(snapshot,config):
    return dict(client_id=client, owner=owner, run_id='ISOLATED-04', trade_authorization='NONE',
                evaluation_at=evaluation,client_snapshot={'payload':snapshot},
                confirmed_target=target_source(snapshot,config,evaluation))

def position(symbol,quantity='5'):
    return dict(contract_id={'QQQ':1001,'VT':1002}[symbol],contract_description=symbol,
        currency='USD',asset_class='STK',position=quantity,market_price='100',average_price='100')

def config_report(folder, snapshot, rows, *, complete=None, account=owner, paged=False):
    snapshot_auth=broker_auth(folder)
    response={'positions':rows}
    if complete is not None: response['positions_complete']=complete
    if paged: response['next_page_token']='MORE'
    latest=dict(file(folder,'positions.json',dict(tool='interactive_brokers_ibkr_get_account_positions',
        arguments={},retrieval_recorded_at=new,response=response, owner=account)),
        owner_authorization_sha256=snapshot_auth['sha256'])
    source=dict(client_id=client,source_db_sha256=snapshot['source_sha256'],member='TEST',
        contract_ids={'QQQ':1001,'VT':1002},owner_authorization=snapshot_auth,current_positions=latest)
    for k,evidence in {'balances':{'balances':[{'currency':'USD','cash_balance':'800','settled_cash':'800'}]},
                       'orders':{'orders':[]}}.items():
        source[k]=file(folder,k+'.json',dict(isError=False,args={},method='get_account_'+k,
            started_at=old,retrieved_at=new,original=evidence))
    classification='\n'.join(list(FORMAL_CLASSES)+['# 第四十九章｜VT／VWRA型','# 第四十六章｜QQQ型'])
    classification_source=dict(file(folder,'classification.md',classification.encode()),source_reference='synthetic classification')
    old_cash=json.dumps(dict(schema='Family.PM.OwnerAvailableCashConfirmation.v1',recorded_at=approved,
        owner_settlement_confirmation={'status':'OWNER_CONFIRMED_SETTLED','confirmed_at':approved},
        accounts=[{'member':'TEST','owner_confirmed_available_cash':'800','currency':'USD'}]))
    accepted=dict(schema_version='Family.PM.OwnerUnfilledBuyConfirmation.v1',
        source_type='DIRECT_OWNER_CONFIRMATION',confirmed_by='synthetic-owner',recorded_at=approved,
        scope={'members':['TEST'],'fact':'CURRENT_UNFILLED_BUY_ORDERS','confirmation_applies_from_current_turn':True,
            **{k:False for k in ('sell_orders_covered','other_commitments_covered','historical_fills_covered','historical_order_states_rewritten')}},
        members={'TEST':{'official_db_sha256':snapshot['source_sha256'],'evidence_state':'OWNER_CONFIRMED',
            'unfilled_buy_order_count':0,'unfilled_buy_orders':[],'unfilled_buy_notional_by_currency':{'USD':'0'},
            'additional_deduction_from_approved_cash':'0','cash_carried_forward':{'TWD':'0','overseas_original_currency_record':'800'}}},
        prior_cash_source={'original_source_utf8':old_cash,'sha256':sha256(old_cash.encode()).hexdigest(),'drive_id':'synthetic'})
    accepted_source=dict(file(folder,'accepted.json',accepted),member='TEST',source_reference='synthetic confirmation')
    return dict(client_id=client,source_db_sha256=snapshot['source_sha256'],classification_source=classification_source,
        current_cash_corroboration=source,owner_financial_confirmation_source=accepted_source,
        position_valuation_inputs={})

def broker_view(folder, req, capture, total, *, settled=None):
    def response(method, data):
        return dict(file(folder,method+'.json',{'status':'fulfilled','value':{'structuredContent':data,'isError':False}}),
                    tool_name=method)
    manifest=file(folder,'broker.json',dict(schema_version='Family.W5.ReadonlyBrokerSnapshot.v1',client_id=client,
        owner=owner,source_db_sha256=req['client_snapshot']['payload']['source_sha256'],captured_at=capture,
        owner_authorization=broker_auth(folder),positions=response('get_account_positions',{'positions':[position('QQQ')]}),
        balances=response('get_account_balances',{'balances':[{'currency':'USD','cash_balance':total,'settled_cash':settled or total}]})))
    return read_broker(req,manifest)

def assert_error(fn,expected):
    try:
        fn()
    except (ValueError,PermissionError) as error:
        assert str(error)==expected,(str(error),expected)
    else: raise AssertionError('missing: '+expected)

with TemporaryDirectory() as d:
    folder=Path(d)
    db,snapshot=database(folder)
    original=db.read_bytes()
    def report(rows,**kw):
        c=config_report(folder,snapshot,rows,**kw)
        r=build_report(request(snapshot,c),c,root)
        assert r['trade_action']=='NO_TRADE' and r['database_written'] is False
        assert db.read_bytes()==original
        asset={x['symbol']:x for x in r['positions']}
        assert set(asset)=={'QQQ','VT'} and Decimal(asset['QQQ']['holding']['quantity'])==5
        return asset,r
    req=request(snapshot,{})
    p=file(folder,'approved.json',dict(schema_version='Family.W8.Menu04AccountApproval.v1',owner=owner,
        source_db_sha256=snapshot['source_sha256'],effective_at=approved,
        cash_snapshot_id='APPROVED',source_reference='same-account synthetic approval',available_cash='800'))
    approval=read_approval(p,req,db_path=db)
    def plan(view):
        proof=from_approved_account(req,approval,view)
        return cash_trial(snapshot,owner,policy,db_path=db,run_id=req['run_id'],broker_view=view,settlement_proof=proof)
    if '--baseline' in sys.argv:
        report([position('QQQ'),position('VT')])
        report([position('QQQ'),position('VT','0')])
        assert_error(lambda:report([position('QQQ')]),'CURRENT_BROKER_CONTRACT_NOT_UNIQUE')
        assert plan(None)['verified_cash_state']['available']==800
        assert_error(lambda:plan(broker_view(folder,req,old,'500')),'MEMBER_NET_CASH_TOTAL_CONFLICT')
        print('.4 reproduced: omitted VT stops report; dated USD 500 rejects approved USD 800')
        sys.exit()
    seen, result = report([position('QQQ'),position('VT')])
    assert seen['VT']['holding']['quantity']=='5'
    print('Both positions: both report at 5 shares')
    seen, result = report([position('QQQ'),position('VT','0.0')])
    assert seen['VT']['holding']['quantity']=='0'
    assert any(x['symbol']=='VT' and x['amount']=='0' for x in result['source_position_valuations']['positions'])
    print('Explicit zero: VT zero, QQQ still 5 shares')
    seen, result = report([position('QQQ')])
    assert seen['VT']['holding']['quantity'] is None
    assert any(x['symbol']=='VT' and x['issue']=='CURRENT_BROKER_POSITION_OMITTED_PENDING' and x['amount'] is None
               for x in result['source_position_valuations']['positions'])
    print('Uncertified omission: only VT pending, QQQ still 5 shares')
    assert_error(lambda:report([position('QQQ'),position('VT'),position('VT')]),'CURRENT_BROKER_CONTRACT_NOT_UNIQUE')
    print('Duplicated VT contract: rejected')
    seen, result = report([position('QQQ')],complete=True)
    assert seen['VT']['holding']['quantity']=='0'
    assert any(x['symbol']=='VT' and x['amount']=='0' for x in result['source_position_valuations']['positions'])
    print('Verified complete same-account snapshot: omitted VT closes at zero')
    for kwargs in ({'complete':True,'paged':True},
                   {'complete':True,'account':{**owner,'account':'OTHER'}}):
        seen,_=report([position('QQQ')],**kwargs)
        assert seen['VT']['holding']['quantity'] is None
    print('Paginated or conflicting account marker: no zero inferred')
    assert Decimal(plan(None)['decimal_values']['available'])==800
    print('No broker capture: USD 800')
    older=plan(broker_view(folder,req,old,'500'))
    assert Decimal(older['decimal_values']['available'])==800 and Decimal(older['decimal_values']['total'])==800
    assert older['superseded_broker_cash_source']['cash']['total']=='500'
    print('Older broker USD 500: historical only, current cash USD 800')
    fresh=plan(broker_view(folder,req,new,'800'))
    assert Decimal(fresh['decimal_values']['available'])==800
    print('Newer broker USD 800: matches approved USD 800')
    assert_error(lambda:plan(broker_view(folder,req,new,'500')),'MEMBER_NET_CASH_EXCEEDS_OBSERVED_SETTLED_CASH')
    print('Newer broker USD 500: rejects approval conflict')
    assert_error(lambda:plan(broker_view(folder,req,new,'800',settled='500')),'MEMBER_NET_CASH_EXCEEDS_OBSERVED_SETTLED_CASH')
    print('Newer total USD 800 but settled USD 500: rejected')
    foreign=broker_view(folder,req,old,'500'); foreign['owner']={**owner,'account':'OTHER'}
    assert_error(lambda:plan(foreign),'MEMBER_SETTLED_CASH_BROKER_BINDING')
    print('Older foreign-account cash: rejected by account scope')
    assert db.read_bytes()==original

    stock = dict(owner=owner, run_id=req['run_id'], claim_id='STOCK',
                 asset_class='EQUITY', amount='450')
    bond = dict(owner=owner, run_id=req['run_id'], claim_id='BOND',
                asset_class='BOND', amount='350')
    budgets = dict(owner=owner, run_id=req['run_id'], available=older['decimal_values']['available'],
                   equity_budget='500', bond_budget='400')
    exact = check_aggregate(**budgets, claims=[stock,bond])
    assert Decimal(exact['available_remaining']) == 0
    assert_error(lambda:check_aggregate(**budgets, claims=[dict(stock,amount='450.01'),bond]),
                 'AGGREGATE_BUDGET_EXCEEDED')
    assert_error(lambda:check_aggregate(**budgets, claims=[stock,dict(bond,claim_id='STOCK')]),
                 'DUPLICATE_OR_MISSING_CLAIM')
    print('Fee-inclusive aggregate limit and duplicate-claim rejection: pass')
