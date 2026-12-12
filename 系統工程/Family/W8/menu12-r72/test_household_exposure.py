from io import BytesIO
from hashlib import sha256
import sqlite3
from datetime import datetime, timezone
import pytest
from openpyxl import Workbook
from test_holdings_review import member_db, CLIENT, DATE
from test_on_demand_project import M, FakeFamilyLogin
import household_exposure as h


def blob(b):
    out=BytesIO()
    b.save(out)
    return out.getvalue()


def fixture():
    b=Workbook()
    s=b.active
    s.title='Sheet3_曝險度項目定義'
    s.append(['Exposure_ID'])
    t=b.create_sheet('Sheet4_標的曝險基準資料')
    t.append(['Ticker'])
    for factor in ['HOLDING.NVDA','SECTOR.TECH','GEO.COUNTRY.US','GEO.REGION.NA']:
        s.append([factor,'',factor,None,None,None,None,factor.rsplit('.',1)[0]])
        for symbol,weight in [('A',.1),('B',.15),('NVDA',1)]:
            t.append([symbol,factor,factor,weight if factor.startswith('HOLDING') else 1,
                      '% of fund','2026-11-20','fixture',None,None,None,None,'KNOWN'])
    t.append(['A','HOLDING.NVDA','NVDA',.9,'% of fund','2099-01-01','fixture',None,None,None,None,'KNOWN'])
    t.append(['C','SECTOR.TECH','Tech',1,'% of equity sleeve','2026-11-20','fixture',None,None,None,None,'KNOWN'])
    return blob(b)


class Store:
    def __init__(self,client):
        self.client=client
        self.file_id=self.registered_id='isolated-'+client
        self.raw=blob(Workbook())
        self.revision=0
    def read(self):
        return self.revision,self.raw
    def backup_verified(self,rev,raw):
        self.backup=raw
        return self.raw==raw
    def replace_if_current(self,rev,updated):
        if self.revision!=rev:
            return False
        self.raw=updated
        self.revision+=1
        return True


@pytest.fixture(params=['AR','JO','MOU','LI'])
def case(request,member_db,tmp_path):
    acc=request.param
    alias=M.FAMILY_NAMES[acc]
    client='fam_'+sha256(acc.encode()).hexdigest()[:32]
    with sqlite3.connect(member_db) as db:
        for name, in db.execute("select name from sqlite_master where type='table'").fetchall():
            db.execute(f'update "{name}" set client_id=?',(client,))
        db.execute('update family_member_identity set family_alias=?',(alias,))
        if acc=='MOU':
            for name in ['final_target_version','final_target_allocation']:
                db.execute('update '+name+' set target_key="MAIN"')
        db.execute("update portfolio_instrument set ticker='NVDA' where instrument_key='STOCK'")
        db.execute("update portfolio_instrument set ticker='A' where instrument_key='EXTRA'")
        db.execute("update portfolio_instrument set ticker='B' where instrument_key='UNKNOWN'")
        db.execute("insert into portfolio_position values (?,?,?,?,?,?)",(client,'US','UNKNOWN','1',DATE,'B'))
        db.execute('update cash_balance_snapshot set reported_cash_minor=1250,normalized_settled_minor=1250')
    def quote(snapshot):
        return dict(client_id=client,source_db_sha256=snapshot['source_sha256'],as_of_utc=DATE,
                    source_reference='fixture',base_currency='TWD',fx={'USD':1},
                    prices={k:dict(amount=str(a),currency=c) for k,a,c in
                            [('STOCK',3,'TWD'),('EXTRA',20,'USD'),('UNKNOWN',20,'USD')]})
    store=Store(client)
    (tmp_path/'draft').mkdir(mode=0o700)
    menu=M.build_project_menu(family_login=FakeFamilyLogin(acc,client),project_name=alias,
        login_account=acc,client_id=client,family_alias=alias,downloaded_db_path=member_db,
        verified_drive_sha256=sha256(member_db.read_bytes()).hexdigest(),official_drive_file_id='fixture',
        family12_downloaded_file_id='fixture',family12_valuation_provider=quote,
        family12_draft_dir=tmp_path/'draft',family12_exposure={'benchmark':fixture(),'store':store})
    menu.login('synthetic-secret')
    result=menu.select(12)
    assert result['status']=='REVIEW_TARGET_READY',result
    return menu,result['result'],store


def calc(result,store,evidence=None):
    return h.calculate(store.client,'next',datetime.now(timezone.utc),result['target'],result['overview'],evidence or {},fixture())


def nv(rows):
    return [r for r in rows if r[15]=='HOLDING.NVDA']


def test_screen(case):
    _,r,s=case
    assert '22.00%' in r['text']
    a=nv(h.read(s.raw,s.client))
    assert sorted(x[20] for x in a)==[.03,.04,.15] and all(x[21]==.22 for x in a)
    assert 'overlap' in r['checks']


def test_accounts(case):
    _,r,s=case
    p=r['overview']['positions']
    a=next(x for x in p if x['ticker']=='NVDA')
    a['market_value_base']='10'
    p.extend([a,dict(a,account_key='US',market_value_base='5'),dict(a,client_id='other',account_key='X')])
    items=nv(calc(r,s))
    assert len(items)==4 and items[0][21]==.22
    with pytest.raises(ValueError):
        h.read(s.raw,'other')


def test_nested(case):
    _,r,s=case
    rows=calc(r,s,{'verified_funds':{'A':{'weights':{'B':1},'stocks':[],'date':'2026-11-20','source':'fixture'}}})
    assert nv(rows)[0][21]==.24
    for kind in ['產業','國家','地區']:
        assert {x[21] for x in rows if x[14]==kind}=={.75}


def test_missing(case):
    _,r,s=case
    p=r['overview']['positions']
    for x in p:
        if x['ticker']=='A':
            x['ticker']='C'
    rows=calc(r,s)
    assert nv(rows)[0][24]=='已知至少'
    assert any(x[19]=='% of equity sleeve' and x[20] is None for x in rows)
    r['overview']['valuation']={'status':'PENDING'}
    assert all(x[21] is None for x in calc(r,s))
    for x in p:
        x.update(asset_type='ETF',ticker='X')
    assert sum(x[24]=='未涵蓋' and x[14]!='部位' for x in calc(r,s))==4


def test_retry(case):
    menu,r,s=case
    n=len(h.read(s.raw,s.client))
    assert menu.select(12)['result']['exposure']['status']=='VERIFIED'
    assert len(h.read(s.raw,s.client))==n and s.revision==2
    h.persist(s,s.client,calc(r,s))
    assert len(h.read(s.raw,s.client))==2*n


def test_report(case):
    _,r,s=case
    rows=h.read(s.raw,s.client)
    q={(a[8],a[9]):a[11] for a in rows if a[14]=='部位' and a[13]!='CASH'}
    vals={(a[8],a[9]):a[12] for a in rows if a[14]=='部位'}
    args=s.raw,s.client,rows[0][2]
    assert h.latest(*args,4,q)['用途']=='沿用'
    vals['TW','STOCK']=25
    assert h.latest(*args,4,q,vals,110)['當輪比例']['HOLDING.NVDA']==h.D(32)/110
    assert h.latest(*args,5,q)['用途'].startswith('舊')
    assert h.latest(*args,4,{})['用途'].startswith('舊')
    assert h.latest(s.raw,s.client,DATE,4,q) is None


def test_conflict(case):
    _,r,s=case
    first=s.replace_if_current
    def race(rev,raw):
        if rev==1:
            first(rev,h.merge(s.raw,calc(r,s)))
        return first(rev,raw)
    s.replace_if_current=race
    rows=calc(r,s)
    for row in rows:
        row[1]='third'
    h.persist(s,s.client,rows)
    assert len(set(row[1] for row in h.read(s.raw,s.client)))==3
    s.file_id='wrong'
    with pytest.raises(ValueError):
        h.persist(s,s.client,rows)
