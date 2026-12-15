"""Apply only the 01 listing change to a private copy of the original Family runtime."""
from pathlib import Path
from alias_writer_patch import apply
import shutil
import sys

HERE = Path(__file__).resolve().parent


def changed(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Unrecognized 01 source: " + old[:64])
    return text.replace(old, new, 1)


def install(family):
    edits = []
    for name in ('W7/first_allocation.py', 'W8/official_mutations.py'):
        path = family / name
        text = path.read_text()
        if '# Menu01.Listing.v1.0.0' not in text:
            # Load relative to this writer even when the gateway uses spec_from_file_location.
            anchor = 'from pathlib import Path'
            loader = """
# Menu01.Listing.v1.0.0
from importlib.util import spec_from_file_location as _listing_spec, module_from_spec as _listing_module
_spec01 = _listing_spec("menu01_classification", Path(__file__).with_name("menu01_classification.py"))
_catalog01 = _listing_module(_spec01)
_spec01.loader.exec_module(_catalog01)
"""
            text = changed(text, anchor, anchor+'\n'+loader)
            if name.startswith('W8'):
                anchor = '        if not existing_keys:\n            db.execute("""INSERT INTO portfolio_instrument'
                text = changed(text, anchor, '        form, asset, basis = _catalog01.classification(db, client, instrument, ticker, exchange, hcur)\n'+anchor)
                text = changed(text, "VALUES(?,?,'STOCK',?,?,?,?,'KNOWN','OWNER_VERIFIED',?,?,?)", "VALUES(?,?,?,?,?,?,?,'KNOWN','OWNER_VERIFIED',?,?,?)")
                text = changed(text, '(client,instrument,ticker,exchange,label,hcur,ref,as_of,now())','(client,instrument,form,ticker,exchange,label,hcur,ref,as_of,now())')
                anchor='    db.execute("""INSERT INTO portfolio_snapshot_run'
                start=text.index('def first_allocation(')
                head,section=text[:start],text[start:]
                section=changed(section,anchor,'    fingerprint = sha256(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()\n    previous = db.execute("""SELECT value_text FROM portfolio_snapshot_item\n        WHERE client_id=? AND run_id=? AND domain_code=\'PROFILE\' AND entity_key=\'MENTOR\'\n          AND field_key=\'first_allocation_request\'""", (client, run_id)).fetchone()\n    if previous:\n        if previous[0] != fingerprint:\n            raise ValueError("INITIAL_SNAPSHOT_REQUEST_COLLISION")\n        return {"status":"STORED","operation":"first_allocation","account_key":account,\n                "run_id":run_id,"position_rows_added":sum(h.get("confirmed_quantity") is not None for h in holdings),\n                "cash_currencies":len(cash),"unconfirmed_quantities_retained_in_history":sum(h.get("confirmed_quantity") is None for h in holdings),\n                "trade_authorization":"NONE","duplicate":True}\n'+anchor)
                anchor='    seen=set()'
                section=changed(section,anchor,'    items.append(("PROFILE","MENTOR","first_allocation_request",fingerprint,"TEXT",None))\n'+anchor)
                text=head+section
                anchor='        quantity=h.get("confirmed_quantity")'
                text=changed(text,anchor,'        items.append(("HOLDING",instrument,"asset_class",asset,"TEXT",None))\n        items.append(("HOLDING",instrument,"classification_source",basis,"TEXT",None))\n'+anchor)
            else:
                anchor="        recorded_holdings.append({"
                text=changed(text,anchor,"        fact = _catalog01.listing(ticker, exchange, currency)\n"+anchor+"\n            'product_classification': {'form':fact['form'], 'asset_class':fact['asset_class'], 'row':fact.get('row')} if fact else None,")
                anchor="            if not found:\n                db.execute('''insert into portfolio_instrument"
                text=changed(text,anchor,'            form, asset, basis = _catalog01.classification(db, client_id, key, ticker, exchange, currency)\n'+anchor)
                text=changed(text,"(client_id,key,'EQUITY',ticker,exchange","(client_id,key,form,ticker,exchange")
                anchor="            item('HOLDING',key,'ticker',ticker)"
                text=changed(text,anchor,anchor+"\n            item('HOLDING',key,'asset_class',asset)\n            item('HOLDING',key,'classification_source',basis)")
            if name.startswith('W8'):
                start=text.index('        existing_keys=db.execute(', text.index('def first_allocation('))
                end=text.index('        if len(existing_keys)',start)
                if 'exchange_code=? AND quote_currency=?' not in text[start:end]:raise ValueError('Unknown W8 listing lookup')
                text=text[:start]+'        existing_keys=_catalog01.existing_listings(db, client, ticker, exchange, hcur)\n'+text[end:]
                text=changed(text,'        key=(ticker,exchange,hcur)','        key=(ticker,_catalog01.venue(exchange),hcur)')
            else:
                start=text.index('            found = db.execute(',text.index('def make_writer('))
                end=text.index('            if len(found)',start)
                if 'exchange_code=? and quote_currency=?' not in text[start:end]:raise ValueError('Unknown W7 listing lookup')
                text=text[:start]+'            found = _catalog01.existing_listings(db, client_id, ticker, exchange, currency)\n'+text[end:]
                text=changed(text,'        key = (ticker, exchange, currency)','        key = (ticker, _catalog01.venue(exchange), currency)')
            compile(text,str(path),'exec')
        text = apply(text, name.startswith("W8"))
        compile(text,str(path),"exec")
        edits.append((path,text))
    for path,text in edits:
        for name in ('menu01_products.json','menu01_classification.py'):
            shutil.copyfile(HERE/name,path.parent/name)
        path.write_text(text)


if __name__ == "__main__":
    install(Path(sys.argv[1]))
