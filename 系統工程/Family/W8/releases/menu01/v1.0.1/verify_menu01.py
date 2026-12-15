"""Use a disposable schema-only family ledger. No Drive access or private account data."""
from pathlib import Path
import argparse
from hashlib import sha256
import json
import sqlite3
import sys
import tempfile
from verify_w7 import check as check_w7

from family_menu02 import read_menu02, VerifiedWork, FAMILY_NAMES

HERE = Path(__file__).resolve().parent
MEMBERS = {"Arthur":"AR","Joseph":"JO","MOU":"MOU","Lilian":"LI"}
WHEN = "2026-12-01T00:00:00Z"


def run(family, menu04, member, baseline=False):
    from types import SimpleNamespace
    from shutil import copyfile
    code=MEMBERS[member]
    client='fam_'+sha256(member.encode()).hexdigest()[:32]
    with tempfile.TemporaryDirectory() as temp:
        from shutil import copytree
        runtime=Path(temp)/'Family'
        for sub in ('W7','W8'):
            copytree(family/sub,runtime/sub)
        family=runtime
        sys.path.insert(0,str(family/'W8'))
        from on_demand_mutations import OnDemandMutationStager
        path=Path(temp)/'isolated.db'
        if not baseline:
            from bind_listing_evidence import bind
            facts=dict(ticker='ETFONLY',exchange='TPEX',currency='TWD',form='ETF',asset_class='PENDING',
                       source_url='https://example.org/isolated-fixture',locator='test row')
            captured=Path(temp)/'evidence.json'
            captured.write_text(json.dumps(facts))
            # Only install fixture evidence into the dedicated temporary replay runtime.
            bind(family,captured,captured,sha256(captured.read_bytes()).hexdigest())
        with sqlite3.connect(path) as db:
            db.executescript((HERE/'fixture-schema.sql').read_text())
            db.execute('PRAGMA foreign_keys=ON')
            alias=FAMILY_NAMES[code]
            db.execute('INSERT INTO family_member_identity(client_id,family_alias,family_alias_key,identity_source,identity_source_file_id,origin_db_sha256,created_at_utc,updated_at_utc) VALUES(?,?,?,?,?,?,?,?)',(client,alias,alias.lower(),'FIXTURE','isolated','0'*64,WHEN,WHEN))
            db.execute("INSERT INTO currency_registry VALUES('TWD',2,'fixture',?,'VERIFIED')",(WHEN,))
            db.execute("""INSERT INTO portfolio_instrument(client_id,instrument_key,instrument_type,ticker,exchange_code,instrument_label,quote_currency,identity_state,source_kind,source_reference,as_of_utc,created_at_utc)
            VALUES(?,'KNOWN_KEY','ETF','TESTETF','TPEX','isolated','TWD','KNOWN','DOCUMENT','fixture product form',?,?)""",(client,WHEN,WHEN))
            db.execute("INSERT INTO currency_registry VALUES('USD',2,'fixture',?,'VERIFIED')",(WHEN,))
        holdings=[dict(ticker=t,exchange=e,currency='TWD',display_name=t,confirmed_quantity='10',reported_market_value='100') for t,e in [('2330','TWSE'),('0050','TWSE'),('00719B','TPEX'),('00956','TWSE'),('00679B','TPEX'),('TESTETF','TPEX'),('ETFONLY','TPEX'),('0050','TESTX')]]
        holdings.append(dict(ticker="NATO",exchange="LSE",currency="USD",display_name="fixture",confirmed_quantity="10",reported_market_value="100"))
        record=dict(interview_confirmed=True,confirmation_reference='ONBOARDING-TEST',as_of_utc=WHEN,mentor_answers={'confirmed':True},request_id='isolated01',holdings=holdings,cash=[])
        def write():
            stager=OnDemandMutationStager(auth=SimpleNamespace(require_login=lambda:code),login_account=code,
                client_id=client,family_alias=FAMILY_NAMES[code],official_drive_file_id='isolated',
                downloaded_db_path=path,verified_drive_sha256=sha256(path.read_bytes()).hexdigest(),staging_dir=temp)
            result=stager.stage('first_allocation',dict(request_id=record['request_id'],record=record,owner_confirmed=True))
            candidate=result['writeback_plan']['candidate']
            assert sha256(Path(candidate['path']).read_bytes()).hexdigest()==candidate['sha256']
            copyfile(candidate['path'],path)
            return result['business_result']
        assert write()['status']=='STORED'
        def read():
            result=read_menu02(account=code, client_id=client,official_file_id='isolated',downloaded_file_id='isolated',db_path=path,drive_sha256=sha256(path.read_bytes()).hexdigest(),verified_work=VerifiedWork(member,2))
            return result['snapshot']
        snapshot=read()
        def values(s):
            tables=s['tables']
            classes={r['entity_key']:r['value_text'] for r in tables['portfolio_snapshot_item'] if r['field_key']=='asset_class'}
            quantities={r['instrument_key']:r['quantity_decimal'] for r in tables['portfolio_position']}
            return {r['ticker']+'@'+r['exchange_code']:[r['instrument_type'],classes.get(r['instrument_key']),str(quantities[r['instrument_key']])] for r in tables['portfolio_instrument']}
        rows=values(snapshot)
        if baseline:
            assert all(rows[t][0]=='STOCK' for t in ('2330@TWSE','0050@TWSE','00719B@TPEX'))
            return {"W8":rows,"W7":check_w7(Path(temp),family,member,code,client,record,rows,True)}
        expected={'2330@TWSE':('STOCK','EQUITY'),'0050@TWSE':('ETF','EQUITY'),'00719B@TPEX':('ETF','BOND'),'00956@TWSE':('ETF','EQUITY'),'00679B@TPEX':('ETF','BOND'),'ETFONLY@TPEX':('ETF','PENDING'),'NATO@LSE':('ETF','EQUITY'),'TESTETF@TPEX':('ETF','PENDING'),'0050@TESTX':('UNKNOWN','PENDING')}
        assert rows=={k:[*v,'10'] for k,v in expected.items()},rows
        assert any(r['instrument_key']=='KNOWN_KEY' and r['ticker']=='TESTETF' for r in snapshot['tables']['portfolio_instrument'])
        assert write().get('duplicate') is True
        assert read()['payload_digest']==snapshot['payload_digest']
        # Test 04 on a second isolated ledger, avoiding the intentionally ambiguous duplicate-symbol control.
        with sqlite3.connect(path) as db:
            for t in ('portfolio_position','portfolio_instrument'):
                keys=[r['instrument_key'] for r in snapshot['tables']['portfolio_instrument'] if r['exchange_code']=='TESTX']
                db.execute(f'DELETE FROM {t} WHERE instrument_key=?',(keys[0],))
        for p in ('W5','W8'):sys.path.insert(0,str(menu04/'系統工程/Family'/p))
        from member_v82_analysis import universe
        target={'payload':{'draft':{'target_lines':[]}}}
        routed=universe(read(),target,'2090-01-01T00:00:00Z',menu04)
        routes={r['symbol']:r['route'] for r in routed['assets']+routed['excluded']}
        assert all(routes[t]=='V82' for t in ('0050','00956')) and all(routes[t]=='V75_SEPARATE' for t in ('00719B','00679B')),routes
        legacy=check_w7(Path(temp),family,member,code,client,record,rows,False)
        return {'holdings':rows,'W7':legacy,'04_verified':{k:routes[k] for k in ('0050','00956','00719B','00679B')},'repeat_unchanged':True}

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('family',type=Path);p.add_argument('menu04',type=Path)
    p.add_argument('--member',choices=MEMBERS);p.add_argument('--baseline',action='store_true')
    a=p.parse_args()
    print(json.dumps({n:run(a.family.resolve(),a.menu04.resolve(),n,a.baseline) for n in ([a.member] if a.member else MEMBERS)},indent=2))
