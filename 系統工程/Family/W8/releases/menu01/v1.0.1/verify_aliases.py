"""Exercise both 01 writers and the v1.0.1 02 reader against disposable databases."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from family_menu02 import read_menu02, HOUSEHOLD_NAMES, FAMILY_NAMES, VerifiedWork
from apply_menu01 import install

HERE=Path(__file__).resolve().parent
PAIRS=[('0050','TWSE','EQUITY'),('00719B','TPEX','BOND'),('00956','TWSE','EQUITY'),('00679B','TPEX','BOND')]

def run(family, member, old=False):
    code=next(k for k,v in HOUSEHOLD_NAMES.items() if v==member)
    client='fam_'+sha256(member.encode()).hexdigest()[:32]
    sys.path[:0]=[str(family/'W7'),str(family/'W8')]
    from first_allocation import make_writer
    from official_mutations import first_allocation
    count=0
    for route in ('W7','W8'):
        for symbol,market,asset in PAIRS:
            suffix='.TW' if market=='TWSE' else '.TWO'
            alias=symbol+suffix
            alternative='XTAI' if market=='TWSE' else 'ROCO'
            for case in ('base','suffix','forward','reverse','both','conflict','wrong_suffix','wrong_market','wrong_currency','accounts','late_history'):
                with TemporaryDirectory() as folder:
                    path=Path(folder)/'test.db'
                    with sqlite3.connect(path) as db:
                        if route=='W8':
                            db.executescript((HERE/'fixture-schema.sql').read_text())
                            db.execute('PRAGMA foreign_keys=ON')
                            db.execute('insert into family_member_identity(client_id,family_alias,family_alias_key,identity_source,identity_source_file_id,origin_db_sha256,created_at_utc,updated_at_utc) values(?,?,?,?,?,?,?,?)',(client,FAMILY_NAMES[code],member.lower(),'synthetic','isolated','0'*64,'2026-12-01T00:00:00Z','2026-12-01T00:00:00Z'))
                            for cur in ('TWD','USD'):
                                db.execute("insert into currency_registry values(?,2,'fixture','2026-12-01T00:00:00Z','VERIFIED')",(cur,))
                        else:
                            db.execute('create table family_member_identity(client_id,family_alias)')
                            db.execute('insert into family_member_identity values(?,?)',(client,FAMILY_NAMES[code]))
                            for table,cols in json.loads((HERE/'w7-fixture-columns.json').read_text()).items():
                                columns=', '.join(c['column']+' '+c['sqlite_type'] for c in cols)
                                db.execute(f'create table {table} ({columns})')
                    def row(t,q,venue=market,currency='TWD'):
                        return dict(ticker=t,confirmed_quantity=str(q),exchange=venue,currency=currency,display_name=t,reported_market_value='15000')
                    def write(rows,n,acct='INITIAL'):
                        with sqlite3.connect(path) as db:
                            rec=dict(holdings=rows,cash=[],as_of_utc=f'2026-12-{n:02}T00:00:00Z',confirmation_reference=f'fixture-{n}',request_id=f'fixture-{n}',interview_confirmed=True,mentor_answers={'confirmed':True},account_key=acct)
                            if route=='W8':
                                result=first_allocation(db,client,rec)
                            else:
                                result=make_writer(client,acct)(db,dict(client_id=client,request_id=rec['request_id'],confirmed_record=rec))
                            assert result['status']=='STORED'
                    if case in ('base','suffix'):
                        write([row(symbol if case=='base' else alias,50)],1)
                    elif case in ('both','conflict'):
                        try:
                            write([row(symbol,50),row(alias,100 if case=='conflict' else 50,alternative)],1)
                        except ValueError as e:
                            assert case=='conflict' and str(e)=='DUPLICATE_HOLDING',e
                            with sqlite3.connect(path) as db:
                                assert db.execute('select count(*) from portfolio_position').fetchone()==(0,)
                            count+=1
                            continue
                        assert case=='both' or old
                    else:
                        write([row(alias if case=='reverse' else symbol,50 if case=='late_history' else 100)],2 if case=='late_history' else 1)
                        second=row(symbol if case=='reverse' else alias,100 if case=='late_history' else 50,alternative)
                        if case=='wrong_currency':second['currency']='USD'
                        if case=='wrong_market':second['exchange']='TPEX' if market=='TWSE' else 'TWSE'
                        if case=='wrong_suffix':second['ticker']=symbol+('.TWO' if market=='TWSE' else '.TW')
                        write([second],1 if case=='late_history' else 2,'SECOND' if case=='accounts' else 'INITIAL')
                    before=sha256(path.read_bytes()).hexdigest()
                    tables=read_menu02(account=code,client_id=client,official_file_id='fixture',downloaded_file_id='fixture',db_path=path,drive_sha256=before,verified_work=VerifiedWork(member,2))['snapshot']['tables']
                    assert sha256(path.read_bytes()).hexdigest()==before
                    products=tables['portfolio_instrument']
                    positions=tables['portfolio_position']
                    if old:
                        if case=='suffix':assert products[0]['instrument_type']=='UNKNOWN'
                        if case in ('forward','reverse'):assert len(products)==2
                    elif case.startswith('wrong_'):
                        assert len(products)==2 and len({r['instrument_key'] for r in positions})==2
                    else:
                        assert len(products)==1 and products[0]['instrument_type']=='ETF'
                        key=products[0]['instrument_key']
                        assert all(r['instrument_key']==key for r in positions)
                        classes={r['value_text'] for r in tables['portfolio_snapshot_item'] if r['field_key']=='asset_class'}
                        assert classes=={asset},classes
                        latest={}
                        for r in sorted(positions,key=lambda r:r['as_of_utc']):
                            latest[r['account_key']]=r['quantity_decimal']
                        assert latest==({'INITIAL':'100','SECOND':'50'} if case=='accounts' else {'INITIAL':'50'}),(case,latest)
                        assert len(positions)==(1 if case in ('base','suffix','both') else 2)
                        if case in ('forward','reverse','late_history'):
                            assert [r['quantity_decimal'] for r in sorted(positions,key=lambda r:r['as_of_utc'])]==['100','50']
                        if case=='both':
                            assert any(r['field_key']=='reported_tickers' and set(json.loads(r['value_text']))=={alias,symbol} for r in tables['portfolio_snapshot_item'])
                    count+=1
    print(member,count,'isolated cases passed; W7/W8 -> 02 v1.0.1; real ledger reads/writes 0')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('base',type=Path)
    parser.add_argument('member',choices=HOUSEHOLD_NAMES.values())
    parser.add_argument('--old',action='store_true')
    args=parser.parse_args()
    assert sha256(args.base.read_bytes()).hexdigest()==json.loads((HERE/'replay-pins.json').read_text())['base']
    with TemporaryDirectory() as temp:
        with ZipFile(args.base) as z:z.extractall(temp)
        family=Path(temp)/'runtime/core/系統工程/Family'
        install(family)
        run(family,args.member,args.old)
