"""Run the W7 writer using its original W5 column fixture; read using the pinned 02."""
import json
import sqlite3
import sys
from pathlib import Path
from hashlib import sha256
from family_menu02 import read_menu02, VerifiedWork, FAMILY_NAMES


def check(directory, family, member, code, client, record, expected, baseline):
    sys.path.insert(0,str(family/'W7'))
    from first_allocation import normalize_request, make_writer
    path=directory/'w7.db'
    with sqlite3.connect(path) as db:
        db.execute('create table family_member_identity(client_id,family_alias)')
        db.execute('insert into family_member_identity values(?,?)',(client,FAMILY_NAMES[code]))
        spec=json.loads(Path(__file__).with_name('w7-fixture-columns.json').read_text())
        for table,cols in spec.items():
            fields=', '.join('"'+col['column']+'" '+col['sqlite_type'] for col in cols)
            db.execute(f'create table "{table}" ({fields})')
        db.execute("insert into portfolio_instrument(client_id,instrument_key,ticker,exchange_code,quote_currency,instrument_type) values(?,'KNOWN_KEY','TESTETF','TPEX','TWD','ETF')",(client,))
        data=normalize_request(record)
        result=make_writer(client,'INITIAL')(db,dict(client_id=client, request_id='isolated01',confirmed_record=data))
        assert result['status']=='STORED'
    snap=read_menu02(account=code, client_id=client,official_file_id='isolated',downloaded_file_id='isolated',db_path=path,drive_sha256=sha256(path.read_bytes()).hexdigest(),verified_work=VerifiedWork(member,2))['snapshot']
    tables=snap['tables']
    quantities={r['instrument_key']:r['quantity_decimal'] for r in tables['portfolio_position']}
    classes={r['entity_key']:r['value_text'] for r in tables['portfolio_snapshot_item'] if r['field_key']=='asset_class'}
    rows={r['ticker']+'@'+r['exchange_code']:[r['instrument_type'],classes.get(r['instrument_key']),str(quantities[r['instrument_key']])] for r in tables['portfolio_instrument']}
    if baseline:
        assert all(rows[k][0]=='EQUITY' for k in ('2330@TWSE','0050@TWSE','00719B@TPEX'))
    else:
        assert rows==expected, rows
    return rows
