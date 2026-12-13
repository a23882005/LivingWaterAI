"""Isolated authenticated Menu 12: identical holdings, partial benchmark revisions."""
from datetime import date
from hashlib import sha256
import sqlite3

import pytest
from openpyxl import Workbook
import household_exposure as h
from test_holdings_review import member_db
from test_household_exposure import Store, blob
from test_on_demand_project import M, FakeFamilyLogin

FACTORS = {
    'GEO.COUNTRY': [('US','美國',.60),('JP','日本',.30),('UK','英國',.10)],
    'GEO.REGION': [('NA','北美',.70),('EU','歐洲',.30)],
    'SECTOR': [('TECH','科技',.60),('FIN','金融',.40)],
    'HOLDING': [('NVDA','輝達',.60),('AAPL','蘋果',.40)],
}
SCENARIOS = [
    ('GEO.COUNTRY',{}), ('GEO.COUNTRY',{'JP':None}), ('GEO.COUNTRY',{'JP':.25}),
    ('GEO.COUNTRY',{'US':.65}), ('GEO.COUNTRY',{'US':.65,'JP':.25,'UK':.10}),
    ('HOLDING',{'NVDA':.55}), ('SECTOR',{'TECH':None}), ('GEO.REGION',{'EU':.35}),
    ('HOLDING',{'AAPL':'STALE'}), ('GEO.COUNTRY',{'US':1.0}),
]

def benchmark(kind='', updates=None, *, manifest=None, ticker='VT'):
    book=Workbook()
    defs=book.active
    defs.title='Sheet3_曝險度項目定義'
    defs.append(['Exposure_ID'])
    sheet=book.create_sheet('Sheet4_標的曝險基準資料')
    sheet.append(['Ticker','Exposure_ID','Name','Exposure_Weight','Basis','As_of_Date','Source_URL',
                  'Note','Quality_Flag','Proxy_Ticker','Proxy_Status','Data_Status','Complete_Snapshot_Factors'])
    for group, members in FACTORS.items():
        for code,name,weight in members:
            key=group+'.'+code
            defs.append([key,None,name,None,None,None,None,group])
            for symbol in [ticker,'OTHER']:
                sheet.append([symbol,key,name,weight,'% of fund','2026-12-10',symbol+'-source',None,None,None,None,'KNOWN'])
            if group==kind and code in (updates or {}):
                value=updates[code]
                stale=value=='STALE'
                sheet.append([ticker,key,name,weight if stale else value,'% of fund','2026-12-11',
                              ticker+'-source',None,'STALE' if stale else None,None,None,
                              'KNOWN' if value is not None else 'UNKNOWN',manifest])
    return blob(book)

@pytest.mark.parametrize('account',['AR','JO','MOU','LI'])
@pytest.mark.parametrize('kind,updates',SCENARIOS)
def test_menu_screen_and_workbook(member_db,tmp_path,account,kind,updates):
    client='fam_'+sha256(account.encode()).hexdigest()[:32]
    alias=M.FAMILY_NAMES[account]
    with sqlite3.connect(member_db) as db:
        for name, in db.execute("select name from sqlite_master where type='table'").fetchall():
            db.execute(f'update "{name}" set client_id=?',(client,))
        db.execute('update family_member_identity set family_alias=?',(alias,))
        if account=='MOU':
            for table in ('final_target_version','final_target_allocation'):
                db.execute('update '+table+' set target_key="MAIN"')
        db.execute("delete from portfolio_position where instrument_key!='EXTRA'")
        db.execute("update portfolio_position set quantity_decimal='1000'")
        db.execute("update portfolio_instrument set ticker='VT' where instrument_key='EXTRA'")
        db.execute('update cash_balance_snapshot set reported_cash_minor=0, normalized_settled_minor=0')
    store=Store(client)
    def run(raw,rid,day):
        with sqlite3.connect(member_db) as db:
            db.execute('update cash_balance_snapshot set as_of_utc=?',(day+'T08:00:00Z',))
        def quote(snapshot):
            return dict(client_id=client,source_db_sha256=snapshot['source_sha256'],
                        as_of_utc=day+'T08:00:00Z',source_reference='test-close',base_currency='TWD',
                        fx={'USD':1},prices={'EXTRA':dict(amount='100',currency='USD')})
        menu=M.build_project_menu(family_login=FakeFamilyLogin(account,client),project_name=alias,
            login_account=account,client_id=client,family_alias=alias,downloaded_db_path=member_db,
            verified_drive_sha256=sha256(member_db.read_bytes()).hexdigest(),official_drive_file_id='fixture',
            family12_downloaded_file_id='fixture',family12_valuation_provider=quote,
            family12_exposure={'benchmark':raw,'store':store,'review_id':rid})
        menu.login('synthetic-secret')
        result=menu.select(12)['result']
        assert result['exposure']['status']=='VERIFIED'
        return result
    first = run(benchmark(),'before','2026-12-10')
    previous=h.read(store.raw,client)
    assert previous[0][6]==100000,first['overview']['valuation']['missing']
    full=len(updates)==len(FACTORS[kind])
    manifest='|'.join(kind+'.'+k for k in updates) if full else None
    raw=benchmark(kind,updates,manifest=manifest)
    result=run(raw,'after','2026-12-11')
    run(raw,'after','2026-12-11')
    saved=h.read(store.raw,client)
    assert [r for r in saved if r[1]=='before']==previous
    current=[r for r in saved if r[1]=='after']
    assert len(current)==len(result['exposure']['rows'])
    comp=result['exposure']['history_comparison']
    assert comp['prior_id']=='before' and not comp['shares']
    lookup={r[15]:r for r in current if r[15]}
    for group,members in FACTORS.items():
        for code,name,old in members:
            key=group+'.'+code
            row=lookup[key]
            assert name in result['text']
            assert row[23]=='VT-source' and row[19]=='% of fund'
            if group==kind and code in updates:
                assert row[22]=='2026-12-11'
                if updates[code] is None:
                    assert row[18] is None and row[21] is None and row[24]=='本項待補'
                elif updates[code]=='STALE':
                    assert row[21] is None and row[24]=='歷史參考'
                else:
                    assert row[21]==updates[code]
            elif group==kind and updates:
                assert row[22]=='2026-12-10' and row[18]==old
                assert row[24] in ('跨日已知','來源合計待核') and row[18]==old
            else:
                assert row[21]==old
    if updates and not full:
        affected=[x for x in comp['items'] if x['kind']==h.KINDS[kind]]
        assert all(x['difference_pp'] is None and '資料涵蓋不同' in x['reasons'] for x in affected)
    assert h.benchmark(raw,date(2026,12,11))[1]['OTHER']==h.benchmark(benchmark(),date(2026,12,11))[1]['OTHER']

def test_explicit_replacement_and_mismatched_declaration():
    edit={'US':.75,'JP':.25}
    def keys(manifest):
        raw=benchmark('GEO.COUNTRY',edit,manifest=manifest,ticker='SECOND')
        return h.benchmark(raw,date(2026,12,11))[1]['SECOND']
    assert 'GEO.COUNTRY.UK' not in keys('GEO.COUNTRY.US|GEO.COUNTRY.JP')
    for claim in (None,'GEO.COUNTRY.US|GEO.COUNTRY.JP|GEO.COUNTRY.UK'):
        assert keys(claim)['GEO.COUNTRY.UK'][-1]=='上次已知'
